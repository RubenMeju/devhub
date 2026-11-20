"""Tests de Mi lista en Home (Fase 2A). Todo aislado en /tmp, sin datos reales."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

TMP_ROOT = tempfile.mkdtemp(prefix="devhub-mylist-home-")
_History = os.path.join(TMP_ROOT, "media_history.json")
_Posters = os.path.join(TMP_ROOT, "media_posters")
_TmdbCache = os.path.join(TMP_ROOT, "media_tmdb_cache.json")


def _movie(i: int, path: str | None = None) -> dict:
    return {
        "id": f"m{i:04d}",
        "title": f"Title {i:04d}",
        "kind": "movie",
        "path": path,
        "poster": None,
        "year": 2001,
        "genres": ["Drama"],
        "rating": 7.0,
        "tmdb_id": 5000 + i,
        "progress_ms": None,
        "duration_ms": 3600,
        "watched_at": None,
    }


class MylistUiCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls._app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from core.image_pipeline import ImagePipelineService
        from core.mylist_store import MyListStore

        self._tmp = tempfile.TemporaryDirectory(prefix="devhub-mlui-")
        self.service = ImagePipelineService(parent=self._app)
        self.store_path = os.path.join(self._tmp.name, "media_mylist.json")
        self.store = MyListStore(self.store_path)
        self.addCleanup(self._pump_service)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _pump_service(self) -> None:
        try:
            self.service.cancel_all()
        except Exception:
            pass
        for _ in range(60):
            self._app.processEvents()
        try:
            self.service.deleteLater()
        except Exception:
            pass
        self._app.processEvents()

    def _pump(self, rounds: int = 40) -> None:
        for _ in range(rounds):
            self._app.processEvents()

    def _poster(self, name: str) -> str:
        from PySide6.QtGui import QColor, QImage

        path = os.path.join(self._tmp.name, name)
        img = QImage(120, 180, QImage.Format.Format_RGB32)
        img.fill(QColor(30, 60, 90))
        img.save(path, "JPG", 80)
        return path

    def _video(self, name: str) -> str:
        path = os.path.join(self._tmp.name, name)
        Path(path).write_bytes(b"\x00")
        return path


class TopBarTests(MylistUiCase):
    def test_mylist_section_and_signal(self) -> None:
        from ui.ocio_topbar import OcioTopBar

        bar = OcioTopBar()
        self.assertIn("mylist", OcioTopBar.SECTIONS)
        got: list = []
        bar.mylist_requested.connect(lambda: got.append(1))
        bar.set_section("mylist")
        self.assertEqual(bar.current_section(), "mylist")
        bar._on_section("mylist")
        self.assertEqual(got, [1])
        # Las secciones previas siguen intactas.
        for section in ("home", "movies", "series", "search"):
            bar.set_section(section)
            self.assertEqual(bar.current_section(), section)
        bar.deleteLater()


class StackTests(MylistUiCase):
    def _stack(self):
        from ui.ocio_home import OcioStack

        stack = OcioStack(image_service=self.service)
        stack.resize(1200, 800)
        stack.show()
        self._pump(5)
        self.addCleanup(stack.deleteLater)
        return stack

    def test_mylist_page_persists_and_switches(self) -> None:
        from ui.ocio_home import OcioStack

        stack = self._stack()
        self.assertEqual(OcioStack.MYLIST, 4)
        movies = [_movie(i) for i in range(10)]
        stack.movies_page.set_model(movies)
        stack.mylist_page.set_model(movies[:3])
        self._pump()
        stack.show_mylist()
        self.assertEqual(stack.currentIndex(), OcioStack.MYLIST)
        self.assertEqual(stack.mylist_page.model_size(), 3)
        stack.show_home()
        stack.show_movies()
        stack.show_mylist()
        self._pump()
        # Modelos persistentes, sin reconstrucción.
        self.assertEqual(stack.movies_page.model_size(), 10)
        self.assertEqual(stack.mylist_page.model_size(), 3)
        bar = stack.mylist_page.grid.scroll.verticalScrollBar()
        self.assertGreaterEqual(bar.maximum(), 0)

    def test_mylist_empty_state(self) -> None:
        stack = self._stack()
        stack.mylist_page.set_model([])
        self._pump()
        self.assertEqual(stack.mylist_page.model_size(), 0)
        self.assertIn("vacía", stack.mylist_page.count_label.text())

    def test_context_wiring_idempotent_and_dispatched(self) -> None:
        from ui.ocio_home import OcioStack, refresh_mylist_context

        stack = self._stack()
        movies = [_movie(i, self._video(f"v{i}.mkv")) for i in range(6)]
        stack.movies_page.set_model(movies)
        self._pump()
        added: list = []
        removed: list = []
        fired: list = []
        members = {movies[0]["id"]}

        class FakeMenu:
            def __init__(self, *a, **k):
                self._actions: list = []

            def addAction(self, text):
                class _A:
                    def __init__(self, outer, text):
                        self._outer = outer
                        self._text = text

                    @property
                    def triggered(self):
                        class _S:
                            def __init__(self, outer, text):
                                self._outer = outer
                                self._text = text

                            def connect(self, cb):
                                self._outer._actions.append((self._text, cb))

                        return _S(self._outer, self._text)

                return _A(self, text)

            def exec(self, *_a, **_k):
                for text, cb in self._actions:
                    fired.append(text)
                    cb()
                return None

        import PySide6.QtWidgets as _qw

        with mock.patch.object(_qw, "QMenu", FakeMenu):
            wired1 = refresh_mylist_context(
                stack,
                is_member=lambda it: it.get("id") in members,
                on_add=added.append,
                on_remove=removed.append,
            )
            self.assertGreater(wired1, 0)
            # Segunda llamada: todo ya cableado, cero nuevo.
            wired2 = refresh_mylist_context(
                stack,
                is_member=lambda it: True,
                on_add=added.append,
                on_remove=removed.append,
            )
            self.assertEqual(wired2, 0)
            # Disparo real del menú en una tarjeta vinculada.
            grid = stack.movies_page.grid
            card = None
            for c, it in zip(grid._pool._cards, grid._bound_items):
                if it["id"] == movies[0]["id"]:
                    card = c
                    break
            self.assertIsNotNone(card)
            card.customContextMenuRequested.emit(card.rect().center())
            self._pump(5)
            # movies[0] es miembro -> "Quitar de Mi lista" -> on_remove.
            self.assertEqual(fired, ["Quitar de Mi lista"])
            self.assertEqual(len(removed), 1)
            self.assertEqual(removed[0]["id"], movies[0]["id"])
            self.assertEqual(added, [])


class OcioTabMylistTests(MylistUiCase):
    """OcioTab con rutas parcheadas a /tmp: sin datos reales."""

    def _tab(self):
        import core.media_manager as _mm
        from ui.ocio_tab import OcioTab

        patches = [
            mock.patch.object(_mm, "MEDIA_HISTORY_FILE", _History),
            mock.patch.object(_mm, "MEDIA_POSTERS_DIR", _Posters),
            mock.patch.object(_mm, "MEDIA_TMDB_CACHE_FILE", _TmdbCache),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        # El store de Mi lista de OcioTab se inyecta en temporal.
        from core.mylist_store import MyListStore

        tab = OcioTab(config={"media": {"history_limit": 50}})
        tab._mylist_store_inst = MyListStore(os.path.join(self._tmp.name, "tab_mylist.json"))
        self.addCleanup(tab.deleteLater)
        return tab

    def test_add_remove_row_and_page(self) -> None:
        tab = self._tab()
        tab.show()
        self._pump(10)
        self.assertTrue(getattr(tab, "_home_ready", False))
        v1, v2 = self._video("m1.mkv"), self._video("m2.mkv")
        p1 = self._poster("p1.jpg")
        tab.add_to_mylist(_movie(1, v1) | {"poster": p1})
        tab.add_to_mylist(_movie(2, v2))
        self._pump(20)
        # Fila Mi lista en cabeza con ambos.
        rails = tab._home_stack.home._rails
        self.assertIn("mylist", rails)
        self.assertEqual(list(rails.keys())[0], "mylist")
        self.assertEqual(rails["mylist"].model_size(), 2)
        self.assertEqual(tab._home_stack.mylist_page.model_size(), 2)
        # Alta idempotente: sin duplicados.
        tab.add_to_mylist(_movie(1, v1) | {"poster": p1})
        self._pump(10)
        self.assertEqual(tab._home_stack.mylist_page.model_size(), 2)
        # Navegación a Mi lista y vuelta conservando scroll de Películas.
        tab._show_movies_view()
        self._pump(10)
        tab._show_mylist_view()
        self._pump(10)
        self.assertEqual(tab._home_stack.currentIndex(), tab._home_stack.MYLIST)
        self.assertEqual(tab._home_topbar.current_section(), "mylist")
        tab._show_home_view()
        self._pump(10)
        # Baja desde la interfaz y fila retirada sin romper el resto.
        item = dict(tab._home_stack.mylist_page.grid._bound_items[0])
        self.assertTrue(tab.remove_from_mylist(item))
        self._pump(20)
        self.assertEqual(tab._home_stack.mylist_page.model_size(), 1)
        remaining = dict(tab._home_stack.mylist_page.grid._bound_items[0])
        self.assertTrue(tab.remove_from_mylist(remaining))
        self._pump(20)
        self.assertEqual(tab._home_stack.mylist_page.model_size(), 0)
        self.assertNotIn("mylist", tab._home_stack.home._rails)

    def test_missing_file_kept_and_cleanup_cancels_own(self) -> None:
        tab = self._tab()
        tab.show()
        self._pump(10)
        v1 = self._video("gone.mkv")
        tab.add_to_mylist(_movie(3, v1))
        self._pump(10)
        self.assertEqual(tab._home_stack.mylist_page.model_size(), 1)
        os.unlink(v1)
        tab._refresh_home()
        self._pump(10)
        # La entrada se conserva aunque falte el archivo.
        self.assertEqual(tab._home_stack.mylist_page.model_size(), 1)
        entries = tab._mylist_store_inst.list_entries()
        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["status"]["available"])
        # Cierre dos veces: idempotente y el servicio sigue operativo.
        tab.cleanup()
        tab.cleanup()
        token = self.service.request(
            self._poster("probe.jpg"), 200, 300, item_id="probe",
            callback=lambda p, k: None,
        )
        self.assertTrue(token)


if __name__ == "__main__":
    unittest.main()
