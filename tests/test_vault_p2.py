"""P2: bóveda multiproceso (sintético, tmp, sin reales).

Bóvedas temporales con contraseñas y credenciales inventadas; la bóveda
real, auth.json y config.json reales nunca se tocan. Multiproceso real
con arranque "spawn" para simular instancias independientes de DevHub
con snapshots obsoletos en memoria.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import stat
import sys
import tempfile
import threading
import time
import traceback
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.vault_manager import (  # noqa: E402
    VaultCorruptedError,
    VaultError,
    VaultManager,
)

FAKE_MASTER = "ficticia-maestra-p2-0001"
FAKE_OTHER = "ficticia-maestra-p2-0002"
FAKE_KEY_A = "tmdb-ficticia-p2-aaaa-harness"
FAKE_KEY_B = "tmdb-ficticia-p2-bbbb-harness"


def _make_vault(path: Path, password: str = FAKE_MASTER) -> VaultManager:
    manager = VaultManager(path)
    manager.create(password)
    return manager


# -- hijos "spawn" (instancias independientes, snapshot obsoleto) ------

def _child_add(path_str: str, password: str, mine, theirs, service: str) -> int:
    """Desbloquea (S0), espera al otro, añade una credencial. 0 ok."""
    from core.vault_manager import VaultManager

    manager = VaultManager(path_str)
    manager.unlock(password)
    before = len(manager.list_entries())
    mine.set()
    if not theirs.wait(timeout=60):
        return 3
    try:
        manager.add_entry(service, "usuario-" + service, "secreto-" + service)
    except Exception:
        return 1
    if len(manager.list_entries()) != before + 1:
        return 2
    return 0


def _child_update(path_str: str, password: str, mine, theirs,
                  entry_id: str, new_password: str) -> int:
    from core.vault_manager import VaultManager

    manager = VaultManager(path_str)
    manager.unlock(password)
    mine.set()
    if not theirs.wait(timeout=60):
        return 3
    try:
        manager.update_entry(entry_id, password=new_password)
    except Exception:
        return 1
    return 0


def _child_delete(path_str: str, password: str, mine, theirs,
                  entry_id: str) -> int:
    from core.vault_manager import VaultManager

    manager = VaultManager(path_str)
    manager.unlock(password)
    mine.set()
    if not theirs.wait(timeout=60):
        return 3
    try:
        manager.delete_entry(entry_id)
    except Exception:
        return 1
    return 0


def _child_tmdb_set(path_str: str, password: str, mine, theirs,
                    key: str) -> int:
    from core.tmdb_key_store import TmdbKeyStore
    from core.vault_manager import VaultManager

    manager = VaultManager(path_str)
    manager.unlock(password)
    mine.set()
    if not theirs.wait(timeout=60):
        return 3
    try:
        TmdbKeyStore(manager).set_key(key)
    except Exception:
        return 1
    return 0


def _child_add_nowait(path_str: str, password: str, service: str) -> int:
    """Añade sin barrera (para pruebas de lectores concurrentes)."""
    from core.vault_manager import VaultManager

    manager = VaultManager(path_str)
    manager.unlock(password)
    try:
        manager.add_entry(service, "usuario-" + service, "secreto-" + service)
    except Exception:
        return 1
    return 0


def _read_text_with_retry(path_str: str) -> str:
    """Lectura cruda para el lector hijo, con reintentos acotados.

    En Windows, abrir ``vault.enc`` mientras otro proceso lo reemplaza
    (``os.replace`` + ACL NTFS en ``_save``) o lo escanea el AV puede
    denegarse transitoriamente (WinError 5/13). Es el mismo fenómeno
    que ``VaultManager._read_envelope`` ya reintenta (10x50 ms); aquí
    se da un presupuesto algo mayor (50x20 ms) porque este lector va
    deliberadamente SIN ``file_lock``. Solo se reintenta
    ``PermissionError`` al abrir/leer: el JSON resultante se valida
    fuera, así que un JSON parcial sigue fallando el test.
    """
    for attempt in range(50):
        try:
            return Path(path_str).read_text(encoding="utf-8")
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.02)
    raise AssertionError("inalcanzable")  # pragma: no cover


def _child_read_loop(path_str: str, password: str, rounds: int, queue) -> None:
    """Lee en bucle; cualquier JSON parcial/incoherente se reporta."""
    from core.vault_manager import VaultManager

    try:
        manager = VaultManager(path_str)
        manager.unlock(password)
        for _ in range(rounds):
            manager.list_entries()
            raw = _read_text_with_retry(path_str)
            envelope = json.loads(raw)
            assert isinstance(envelope, dict) and envelope.get("token")
    except Exception:  # noqa: BLE001
        queue.put(traceback.format_exc())
        return
    queue.put(None)


def _child_hold_lock(path_str: str, marker_str: str) -> None:
    """Toma file_lock de la bóveda y duerme (para prueba de liberación)."""
    import time

    from core.filelock import file_lock

    lock = Path(path_str).with_name(Path(path_str).stem + ".lock")
    with file_lock(lock):
        Path(marker_str).write_text("held", encoding="utf-8")
        time.sleep(60)


class VaultMultiprocessP2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.vault_file = self.root / "vault.enc"
        self.ctx = mp.get_context("spawn")

    def tearDown(self) -> None:
        self.tmp.cleanup()
        self.assertEqual(mp.active_children(), [])

    # -- helpers ------------------------------------------------------
    def _run(self, proc, timeout: int = 180) -> None:
        proc.start()
        proc.join(timeout=timeout)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=30)
            self.fail("proceso hijo no terminó (posible interbloqueo)")
        self.assertEqual(proc.exitcode, 0)

    def _services(self, password: str = FAKE_MASTER) -> dict:
        fresh = VaultManager(self.vault_file)
        fresh.unlock(password)
        return {e["service"]: e for e in fresh.list_entries()}

    # -- 1-3. escenario obligatorio: snapshots obsoletos ---------------
    def test_two_processes_add_distinct_both_survive(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.lock()
        ev_a, ev_b = self.ctx.Event(), self.ctx.Event()
        p1 = self.ctx.Process(
            target=_child_add,
            args=(str(self.vault_file), FAKE_MASTER, ev_a, ev_b, "svc-alfa"),
        )
        p2 = self.ctx.Process(
            target=_child_add,
            args=(str(self.vault_file), FAKE_MASTER, ev_b, ev_a, "svc-beta"),
        )
        p1.start()
        p2.start()
        for p in (p1, p2):
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        services = self._services()
        self.assertIn("svc-alfa", services)
        self.assertIn("svc-beta", services)
        self.assertEqual(len(services), 2)

    def test_two_processes_update_distinct(self) -> None:
        manager = _make_vault(self.vault_file)
        e1 = manager.add_entry("svc-uno", "u1", "p1-vieja")
        e2 = manager.add_entry("svc-dos", "u2", "p2-vieja")
        manager.lock()
        ev_a, ev_b = self.ctx.Event(), self.ctx.Event()
        p1 = self.ctx.Process(
            target=_child_update,
            args=(str(self.vault_file), FAKE_MASTER, ev_a, ev_b,
                  e1["id"], "p1-nueva"),
        )
        p2 = self.ctx.Process(
            target=_child_update,
            args=(str(self.vault_file), FAKE_MASTER, ev_b, ev_a,
                  e2["id"], "p2-nueva"),
        )
        p1.start()
        p2.start()
        for p in (p1, p2):
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        services = self._services()
        self.assertEqual(services["svc-uno"]["password"], "p1-nueva")
        self.assertEqual(services["svc-dos"]["password"], "p2-nueva")

    def test_concurrent_delete_preserves_others(self) -> None:
        manager = _make_vault(self.vault_file)
        e1 = manager.add_entry("svc-borrar", "u", "p")
        e2 = manager.add_entry("svc-tocar", "u", "p-vieja")
        manager.add_entry("svc-quieta", "u", "p")
        manager.lock()
        ev_a, ev_b = self.ctx.Event(), self.ctx.Event()
        p1 = self.ctx.Process(
            target=_child_delete,
            args=(str(self.vault_file), FAKE_MASTER, ev_a, ev_b, e1["id"]),
        )
        p2 = self.ctx.Process(
            target=_child_update,
            args=(str(self.vault_file), FAKE_MASTER, ev_b, ev_a,
                  e2["id"], "p-nueva"),
        )
        p1.start()
        p2.start()
        for p in (p1, p2):
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        services = self._services()
        self.assertNotIn("svc-borrar", services)
        self.assertEqual(services["svc-tocar"]["password"], "p-nueva")
        self.assertIn("svc-quieta", services)
        self.assertEqual(len(services), 2)

    # -- 4-6. varios escritores + TMDB -----------------------------------
    def test_many_writers_no_loss(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.lock()
        events = [self.ctx.Event() for _ in range(4)]
        procs = [
            self.ctx.Process(
                target=_child_add,
                args=(str(self.vault_file), FAKE_MASTER, events[n],
                      events[(n + 1) % 4], f"svc-{n}"),
            )
            for n in range(4)
        ]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        services = self._services()
        for n in range(4):
            self.assertIn(f"svc-{n}", services)
        self.assertEqual(len(services), 4)

    def test_tmdb_set_concurrent_with_add(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.lock()
        ev_a, ev_b = self.ctx.Event(), self.ctx.Event()
        p1 = self.ctx.Process(
            target=_child_add,
            args=(str(self.vault_file), FAKE_MASTER, ev_a, ev_b, "svc-x"),
        )
        p2 = self.ctx.Process(
            target=_child_tmdb_set,
            args=(str(self.vault_file), FAKE_MASTER, ev_b, ev_a, FAKE_KEY_A),
        )
        p1.start()
        p2.start()
        for p in (p1, p2):
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
            self.assertEqual(p.exitcode, 0)
        services = self._services()
        self.assertIn("svc-x", services)
        fresh = VaultManager(self.vault_file)
        fresh.unlock(FAKE_MASTER)
        self.assertEqual(fresh.get_tmdb_api_key(), FAKE_KEY_A)

    def test_readers_during_writes_never_partial(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-base", "u", "p")
        manager.lock()
        queue = self.ctx.Queue()
        writers = [
            self.ctx.Process(
                target=_child_add_nowait,
                args=(str(self.vault_file), FAKE_MASTER, f"svc-w{n}"),
            )
            for n in range(2)
        ]
        readers = [
            self.ctx.Process(
                target=_child_read_loop,
                args=(str(self.vault_file), FAKE_MASTER, 60, queue),
            )
            for _ in range(2)
        ]
        for p in writers + readers:
            p.start()
        for p in writers + readers:
            p.join(timeout=180)
            if p.is_alive():
                p.terminate()
                p.join(timeout=30)
                self.fail("hijo no terminó (interbloqueo)")
        errors = [queue.get(timeout=30) for _ in readers]
        self.assertEqual(errors, [None, None])
        # El return de los hijos spawn se descarta (exitcode 0 aunque
        # devuelvan 1): la prueba real de que los escritores guardaron
        # es el estado final en disco.
        services = self._services()
        self.assertIn("svc-base", services)
        self.assertIn("svc-w0", services)
        self.assertIn("svc-w1", services)

    # -- 7-9. integridad: corrupto / indescifrable / lectura ------------
    def test_corrupt_envelope_preserved_bytewise(self) -> None:
        manager = _make_vault(self.vault_file)
        before_entries = manager.list_entries()
        raw = self.vault_file.read_bytes()
        self.vault_file.write_bytes(b"{no es una boveda...")
        with self.assertRaises(VaultCorruptedError):
            manager.add_entry("svc-nueva", "u", "p")
        self.assertEqual(self.vault_file.read_bytes(), b"{no es una boveda...")
        self.assertEqual(manager.list_entries(), before_entries)
        _ = raw

    def test_undecryptable_envelope_never_overwritten(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-mia", "u", "p")
        other_path = self.root / "otra-vault.enc"
        other = VaultManager(other_path)
        other.create(FAKE_OTHER)
        foreign = other_path.read_bytes()
        self.vault_file.write_bytes(foreign)
        before_entries = manager.list_entries()
        with self.assertRaises(VaultError):
            manager.add_entry("svc-otra", "u", "p")
        # El sobre ajeno sigue intacto: no se sobrescribió.
        self.assertEqual(self.vault_file.read_bytes(), foreign)
        self.assertEqual(manager.list_entries(), before_entries)

    def test_read_error_no_overwrite_no_false_memory(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-a", "u", "p")
        before_raw = self.vault_file.read_bytes()
        before_mem = manager.list_entries()
        # La lectura del envelope es acotada vía Path.open("rb"), no
        # read_text: el mock debe cortar ahí (como en test_config_load_p3).
        with mock.patch.object(
            Path, "open", side_effect=OSError("EACCES ficticio")
        ):
            with self.assertRaises(VaultCorruptedError):
                manager.add_entry("svc-b", "u", "p")
        self.assertEqual(self.vault_file.read_bytes(), before_raw)
        self.assertEqual(manager.list_entries(), before_mem)

    # -- 10-11. escritura: fallo sin memoria falsa + limpieza -----------
    def test_write_error_no_false_memory(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-a", "u", "p")
        before_raw = self.vault_file.read_bytes()
        before_mem = manager.list_entries()
        with mock.patch(
            "tempfile.mkstemp", side_effect=OSError("disco ficticio lleno")
        ):
            with self.assertRaises(VaultError):
                manager.add_entry("svc-b", "u", "p")
        self.assertEqual(self.vault_file.read_bytes(), before_raw)
        self.assertEqual(manager.list_entries(), before_mem)

    def test_replace_failure_cleans_tmp(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-a", "u", "p")
        before_raw = self.vault_file.read_bytes()
        with mock.patch("os.replace", side_effect=OSError("fallo ficticio")):
            with self.assertRaises(VaultError):
                manager.add_entry("svc-b", "u", "p")
        leftovers = list(self.root.glob(".vault-*.tmp"))
        self.assertEqual(leftovers, [])
        self.assertEqual(self.vault_file.read_bytes(), before_raw)
        # Operativa tras el fallo.
        entry = manager.add_entry("svc-c", "u", "p")
        self.assertIn("svc-c", {e["service"] for e in manager.list_entries()})
        _ = entry

    # -- 12-13. reinicio + formato ----------------------------------------
    def test_reunlock_recovers_all(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-1", "u", "p")
        from core.tmdb_key_store import TmdbKeyStore

        TmdbKeyStore(manager).set_key(FAKE_KEY_A)
        fresh = VaultManager(self.vault_file)
        fresh.unlock(FAKE_MASTER)
        self.assertEqual(
            {e["service"] for e in fresh.list_entries()}, {"svc-1"}
        )
        self.assertEqual(fresh.get_tmdb_api_key(), FAKE_KEY_A)

    def test_format_compat_and_private_perms(self) -> None:
        manager = _make_vault(self.vault_file)
        manager.add_entry("svc-a", "u", "p")
        envelope = json.loads(self.vault_file.read_text(encoding="utf-8"))
        self.assertEqual(
            set(envelope), {"version", "kdf", "iterations", "salt", "token"}
        )
        if os.name != "nt":
            mode = stat.S_IMODE(os.stat(self.vault_file).st_mode)
            self.assertEqual(mode & 0o077, 0)

    # -- 14. TmdbKeyStore ---------------------------------------------------
    def test_tmdb_store_roundtrip_and_generation(self) -> None:
        from core.tmdb_key_store import TmdbKeyNotFoundError, TmdbKeyStore

        manager = _make_vault(self.vault_file)
        store = TmdbKeyStore(manager)
        gen0 = store.generation
        store.set_key(FAKE_KEY_A)
        self.assertEqual(store.get_key(), FAKE_KEY_A)
        self.assertFalse(store.is_fresh(gen0))
        snap = store.acquire_snapshot()
        self.assertEqual(snap.key, FAKE_KEY_A)
        self.assertTrue(store.is_fresh(snap.generation))
        store.delete_key()
        with self.assertRaises(TmdbKeyNotFoundError):
            store.get_key()

    # -- 15-17. bloqueos -----------------------------------------------------
    def test_lock_order_gate_before_file(self) -> None:
        manager = _make_vault(self.vault_file)
        seen: list = []
        real_lock = manager._persist_gate

        from core import vault_manager as vm

        real_file_lock = vm.file_lock

        def _spy(path):
            # El gate pasó de Lock a RLock, que no tiene locked(); el
            # spy corre en el hilo que ya lo posee, así que _is_owned()
            # basta para comprobar el orden gate -> file_lock.
            locked = getattr(real_lock, "locked", None)
            seen.append(locked() if locked is not None else real_lock._is_owned())
            return real_file_lock(path)

        with mock.patch.object(vm, "file_lock", _spy):
            manager.add_entry("svc-a", "u", "p")
            from core.tmdb_key_store import TmdbKeyStore

            TmdbKeyStore(manager).set_key(FAKE_KEY_A)
            manager.update_entry(
                manager.list_entries()[0]["id"], password="nueva"
            )
        self.assertTrue(seen)
        self.assertTrue(all(seen), "file_lock sin _persist_gate")

    def test_locks_released_on_exception(self) -> None:
        manager = _make_vault(self.vault_file)
        with mock.patch.object(
            manager, "_save", side_effect=OSError("fallo ficticio")
        ):
            with self.assertRaises(OSError):
                manager.add_entry("svc-a", "u", "p")
        # Ambos bloqueos liberados: la siguiente operación funciona.
        entry = manager.add_entry("svc-b", "u", "p")
        self.assertEqual(entry["service"], "svc-b")

    def test_threads_no_deadlock(self) -> None:
        manager = _make_vault(self.vault_file)
        errors: list = []

        def _adder(n: int) -> None:
            try:
                for i in range(5):
                    manager.add_entry(f"hilo-{n}-{i}", "u", "p")
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        def _reader() -> None:
            try:
                for _ in range(50):
                    manager.list_entries()
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=_adder, args=(n,)) for n in range(3)]
        threads += [threading.Thread(target=_reader) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
            self.assertFalse(t.is_alive(), "hilo bloqueado (interbloqueo)")
        self.assertEqual(errors, [])
        self.assertEqual(len(manager.list_entries()), 15)

    @unittest.skipIf(os.name == "nt", "fcntl no disponible en Windows")
    def test_killed_process_releases_lock(self) -> None:
        import fcntl

        _make_vault(self.vault_file).lock()
        marker = self.root / "held.marker"
        child = self.ctx.Process(
            target=_child_hold_lock, args=(str(self.vault_file), str(marker))
        )
        child.start()
        try:
            for _ in range(300):
                if marker.exists():
                    break
                import time

                time.sleep(0.1)
            self.assertTrue(marker.exists(), "el hijo no tomó el bloqueo")
            child.terminate()
            child.join(timeout=30)
        finally:
            if child.is_alive():
                child.kill()
                child.join(timeout=30)
        lock_path = self.vault_file.with_name(self.vault_file.stem + ".lock")
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            self.fail("el bloqueo sobrevivió al proceso terminado")
        finally:
            os.close(fd)
        # Y la bóveda sigue operativa.
        manager = _make_vault(self.root / "vault2.enc")
        manager.add_entry("svc-ok", "u", "p")
        self.assertEqual(len(manager.list_entries()), 1)

    def test_orphan_tmp_ignored(self) -> None:
        manager = _make_vault(self.vault_file)
        orphan = self.root / ".vault-huerfano.tmp"
        orphan.write_bytes(b"{}")
        entry = manager.add_entry("svc-a", "u", "p")
        self.assertEqual(entry["service"], "svc-a")
        self.assertTrue(orphan.exists(), "el huérfano ajeno no debe tocarse")


if __name__ == "__main__":
    unittest.main()
