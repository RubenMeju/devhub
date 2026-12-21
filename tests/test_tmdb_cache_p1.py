"""P1: caché TMDB multiproceso (sintético, tmp, sin reales).

Datos ficticios en directorios temporales; el archivo real del usuario
nunca se toca. Usa ``multiprocessing`` con arranque "spawn" para
simular instancias independientes de DevHub (caché en memoria fría).
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import stat
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import core.media_manager as mm  # noqa: E402


def _record(title: str, year: int = 2020) -> dict:
    return {
        "tmdb_id": 1,
        "title": title,
        "year": year,
        "overview": "Sinopsis ficticia",
        "rating": 7.0,
        "genres": ["Drama"],
        "poster_url": "/p.jpg",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }


# -- hijos "spawn" (instancias independientes, memoria fría) ----------

def _child_save(path_str: str, pairs: list) -> int:
    """Guarda pares (clave, título); 0 ok, 1 fallo."""
    import core.media_manager as m

    m.MEDIA_TMDB_CACHE_FILE = Path(path_str)
    m._clear_tmdb_memory_cache()
    for key, title in pairs:
        if not m.save_tmdb_record(key, _record(title)):
            return 1
    return 0


def _child_save_synced(path_str: str, pairs: list, mine, theirs) -> int:
    """Igual que _child_save pero sincroniza tras la lectura en frío.

    Ambos hijos leen el snapshot inicial antes de que ninguno escriba:
    sin exclusión interproceso el segundo ``replace`` pisaría al primero
    (pérdida determinista en el código antiguo); con el lock P1 ambas
    escrituras sobreviven.
    """
    import core.media_manager as m

    m.MEDIA_TMDB_CACHE_FILE = Path(path_str)
    m._clear_tmdb_memory_cache()
    if m.get_tmdb_record("base") is None:
        return 2
    mine.set()
    if not theirs.wait(timeout=60):
        return 3
    for key, title in pairs:
        if not m.save_tmdb_record(key, _record(title)):
            return 1
    return 0


def _read_text_with_retry(path_str: str) -> str:
    """Lectura cruda para el lector hijo, con reintentos acotados.

    En Windows, abrir el caché mientras otro proceso lo reemplaza
    (``os.replace``) o lo escanea el AV puede denegarse
    transitoriamente (WinError 5/13). Este lector va deliberadamente
    SIN el ``file_lock`` de la caché, así que la apertura se reintenta
    (50x20 ms); solo ``PermissionError``: el JSON resultante se valida
    fuera, así que un JSON parcial sigue fallando el test. Gemelo del
    helper homónimo en ``test_vault_p2`` (mismo flake en CI Windows).
    """
    for attempt in range(50):
        try:
            return Path(path_str).read_text(encoding="utf-8")
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.02)
    raise AssertionError("inalcanzable")  # pragma: no cover


def _child_read_loop(path_str: str, rounds: int, queue) -> None:
    """Lee en bucle; cualquier JSON parcial/incoherente se reporta."""
    import core.media_manager as m

    m.MEDIA_TMDB_CACHE_FILE = Path(path_str)
    m._clear_tmdb_memory_cache()
    try:
        for _ in range(rounds):
            m.get_tmdb_record("base")
            raw = _read_text_with_retry(path_str)
            data = json.loads(raw)
            if not isinstance(data, dict):
                queue.put("raiz-no-dict")
                return
    except Exception:  # noqa: BLE001
        queue.put(traceback.format_exc())
        return
    queue.put(None)


class TmdbMultiprocessCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cache_file = self.root / "media_tmdb_cache.json"
        self._patcher = mock.patch.object(mm, "MEDIA_TMDB_CACHE_FILE", self.cache_file)
        self._patcher.start()
        mm._clear_tmdb_memory_cache()
        self.ctx = mp.get_context("spawn")

    def tearDown(self) -> None:
        self._patcher.stop()
        mm._clear_tmdb_memory_cache()
        self.tmp.cleanup()
        # Sin hijos huérfanos: la suite no deja procesos activos.
        self.assertEqual(mp.active_children(), [])

    # -- helpers ------------------------------------------------------
    def _write(self, data: dict) -> None:
        self.cache_file.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")

    def _run_child(self, target, args, timeout: int = 120) -> int:
        proc = self.ctx.Process(target=target, args=args)
        proc.start()
        proc.join(timeout=timeout)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=30)
            self.fail("proceso hijo no terminó (posible interbloqueo)")
        self.assertEqual(proc.exitcode, 0)
        return proc.exitcode

    # -- 1-2. lectura inexistente / válida -----------------------------
    def test_missing_file_state_and_save_creates(self) -> None:
        self.assertFalse(self.cache_file.exists())
        self.assertIsNone(mm.get_tmdb_record("x"))
        self.assertEqual(mm.tmdb_cache_state()[0], "missing")
        self.assertTrue(mm.save_tmdb_record("k1", _record("Nueva")))
        self.assertEqual(mm.get_tmdb_record("k1")["title"], "Nueva")

    def test_valid_read_state_ok(self) -> None:
        self._write({"a": _record("A")})
        self.assertEqual(mm.get_tmdb_record("a")["title"], "A")
        self.assertEqual(mm.tmdb_cache_state()[0], "ok")

    # -- 3-4. corrupta: vacía / truncada / inválida / no-dict ---------
    def test_corrupt_variants_preserved(self) -> None:
        for raw in (b"", b"   \n", b'{"a":', b"{no es json", b"[1,2]", b'"x"'):
            with self.subTest(raw=raw):
                self.cache_file.write_bytes(raw)
                mm._clear_tmdb_memory_cache()
                self.assertIsNone(mm.get_tmdb_record("cualquiera"))
                self.assertEqual(mm.tmdb_cache_state()[0], "corrupt")
                self.assertFalse(mm.save_tmdb_record("nueva", _record("N")))
                self.assertEqual(self.cache_file.read_bytes(), raw)
                self.assertIsNone(mm.get_tmdb_record("nueva"))

    # -- 5. ilegible / E-S ----------------------------------------------
    def test_unreadable_preserved(self) -> None:
        self._write({"a": _record("A")})
        before = self.cache_file.read_bytes()
        with mock.patch.object(Path, "read_text", side_effect=OSError("EACCES ficticio")):
            mm._clear_tmdb_memory_cache()
            self.assertIsNone(mm.get_tmdb_record("a"))
            self.assertEqual(mm.tmdb_cache_state()[0], "unreadable")
            self.assertFalse(mm.save_tmdb_record("nueva", _record("N")))
        self.assertEqual(self.cache_file.read_bytes(), before)

    # -- 6. byte a byte tras leer + actualizar --------------------------
    def test_corrupt_byte_preservation_after_read_and_save(self) -> None:
        raw = b'{"truncado": true,\n'
        self.cache_file.write_bytes(raw)
        mm.get_tmdb_record("q")
        mm.save_tmdb_record("q", _record("Q"))
        self.assertEqual(self.cache_file.read_bytes(), raw)

    # -- 7. dos procesos, claves distintas ------------------------------
    def test_two_processes_distinct_keys_no_loss(self) -> None:
        self._write({"base": _record("Base")})
        mm._clear_tmdb_memory_cache()
        left = [(f"izq-{i}", f"Izq {i}") for i in range(10)]
        right = [(f"der-{i}", f"Der {i}") for i in range(10)]
        ev_left = self.ctx.Event()
        ev_right = self.ctx.Event()
        p1 = self.ctx.Process(
            target=_child_save_synced,
            args=(str(self.cache_file), left, ev_left, ev_right),
        )
        p2 = self.ctx.Process(
            target=_child_save_synced,
            args=(str(self.cache_file), right, ev_right, ev_left),
        )
        p1.start()
        p2.start()
        p1.join(timeout=120)
        p2.join(timeout=120)
        for p in (p1, p2):
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        mm._clear_tmdb_memory_cache()
        data = json.loads(self.cache_file.read_text(encoding="utf-8"))
        self.assertIn("base", data)
        for key, _ in left + right:
            self.assertIn(key, data, f"entrada perdida: {key}")
        self.assertEqual(len(data), 21)

    # -- 8. lectores concurrentes: nunca JSON parcial --------------------
    def test_readers_never_see_partial_json(self) -> None:
        self._write({"base": _record("Base")})
        queue = self.ctx.Queue()
        writers = [
            self.ctx.Process(
                target=_child_save,
                args=(str(self.cache_file), [(f"w{n}-{i}", f"W {n}-{i}") for i in range(15)]),
            )
            for n in range(2)
        ]
        readers = [
            self.ctx.Process(target=_child_read_loop, args=(str(self.cache_file), 150, queue))
            for _ in range(3)
        ]
        for p in writers + readers:
            p.start()
        for p in writers + readers:
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
        for p in writers:
            self.assertEqual(p.exitcode, 0)
        errors = [queue.get(timeout=30) for _ in readers]
        self.assertEqual(errors, [None, None, None])

    # -- 9. varios escritores, misma + distintas ------------------------
    def test_many_writers_same_and_distinct_keys(self) -> None:
        self._write({"base": _record("Base")})
        mm._clear_tmdb_memory_cache()
        procs = [
            self.ctx.Process(
                target=_child_save,
                args=(str(self.cache_file), [("comun", f"Comun {n}"), (f"p{n}", f"P {n}")]),
            )
            for n in range(4)
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=120)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        mm._clear_tmdb_memory_cache()
        data = json.loads(self.cache_file.read_text(encoding="utf-8"))
        self.assertIn("base", data)
        self.assertIn("comun", data)
        for n in range(4):
            self.assertIn(f"p{n}", data)

    # -- 10-11. fallos mkstemp / replace --------------------------------
    def test_mkstemp_failure_keeps_everything(self) -> None:
        self._write({"a": _record("A")})
        mm.get_tmdb_record("a")
        before = self.cache_file.read_bytes()
        with mock.patch("tempfile.mkstemp", side_effect=OSError("disco lleno")):
            self.assertFalse(mm.save_tmdb_record("nueva", _record("N")))
        self.assertEqual(self.cache_file.read_bytes(), before)
        self.assertEqual(mm.get_tmdb_record("a")["title"], "A")
        self.assertIsNone(mm.get_tmdb_record("nueva"))

    def test_replace_failure_keeps_original(self) -> None:
        self._write({"a": _record("A")})
        mm.get_tmdb_record("a")
        before = self.cache_file.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("fallo ficticio")):
            self.assertFalse(mm.save_tmdb_record("nueva", _record("N")))
        self.assertEqual(self.cache_file.read_bytes(), before)
        self.assertEqual(mm.get_tmdb_record("a")["title"], "A")

    # -- 12. limpieza de temporales --------------------------------------
    def test_no_temp_left_behind(self) -> None:
        self._write({"a": _record("A")})
        with mock.patch("os.replace", side_effect=OSError("fallo ficticio")):
            mm.save_tmdb_record("nueva", _record("N"))
        leftovers = list(self.root.glob("*.tmp")) + list(self.root.glob("*.tmp*"))
        self.assertEqual(leftovers, [])
        self.assertTrue(mm.save_tmdb_record("ok", _record("Ok")))
        self.assertEqual(
            [p.name for p in self.root.iterdir() if p.suffix == ".tmp"],
            [],
        )

    # -- 14. orden hilo -> proceso ---------------------------------------
    def test_lock_order_thread_before_process(self) -> None:
        self._write({"a": _record("A")})
        seen: list = []
        real_lock = mm.file_lock

        def _spy(path):
            seen.append(mm._TMDB_CACHE_LOCK.locked())
            return real_lock(path)

        with mock.patch.object(mm, "file_lock", _spy):
            mm.get_tmdb_record("a")
            mm.save_tmdb_record("b", _record("B"))
        self.assertTrue(seen)
        self.assertTrue(all(seen), "file_lock adquirido sin _TMDB_CACHE_LOCK")

    # -- coherencia: cambio externo visible ------------------------------
    def test_external_update_visible_after_reload(self) -> None:
        self._write({"a": _record("Uno")})
        self.assertEqual(mm.get_tmdb_record("a")["title"], "Uno")
        self._write({"a": _record("Dos"), "b": _record("B")})
        self.assertEqual(mm.get_tmdb_record("a")["title"], "Dos")
        self.assertEqual(mm.get_tmdb_record("b")["title"], "B")

    # -- permisos restrictivos (POSIX) ------------------------------------
    @unittest.skipIf(os.name == "nt", "permisos POSIX no aplican en Windows")
    def test_written_file_is_private(self) -> None:
        mm.save_tmdb_record("k", _record("K"))
        mode = stat.S_IMODE(os.stat(self.cache_file).st_mode)
        self.assertEqual(mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
