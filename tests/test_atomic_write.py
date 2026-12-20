"""Tests de core/atomic_write.py (Fase 4): escritura atómica compartida.

Verifica el contrato: temporal en el mismo directorio + fsync +
replace, modo privado, y que una interrupción a mitad de copia deja
el destino anterior intacto sin temporales abandonados.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.atomic_write import atomic_copy_file, atomic_write_bytes  # noqa: E402

POSIX = os.name != "nt"


class AtomicWriteBytesTests(unittest.TestCase):
    def test_writes_content_with_private_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "sub" / "datos.txt"
            atomic_write_bytes(dest, b"contenido ficticio")
            self.assertEqual(dest.read_bytes(), b"contenido ficticio")
            # Sin temporales abandonados junto al destino.
            self.assertEqual(
                [p.name for p in dest.parent.iterdir()], ["datos.txt"]
            )
            if POSIX:
                self.assertEqual(
                    stat.S_IMODE(dest.stat().st_mode), 0o600
                )
                self.assertEqual(
                    stat.S_IMODE(dest.parent.stat().st_mode), 0o700
                )

    def test_overwrite_replaces_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "datos.txt"
            atomic_write_bytes(dest, b"viejo")
            atomic_write_bytes(dest, b"nuevo-contenido")
            self.assertEqual(dest.read_bytes(), b"nuevo-contenido")


class AtomicCopyFileTests(unittest.TestCase):
    def test_copies_content_mode_and_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "origen.bin"
            src.write_bytes(b"datos" * 1000)
            os.chmod(src, 0o644)
            os.utime(src, (1_000_000_000, 1_000_000_000))
            dest = base / "destino.bin"

            atomic_copy_file(src, dest)

            self.assertEqual(dest.read_bytes(), src.read_bytes())
            self.assertEqual(int(dest.stat().st_mtime), 1_000_000_000)
            if POSIX:
                # Privado aunque el origen sea 0644.
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)

    def test_interrupted_copy_preserves_previous_destination(self) -> None:
        def flaky_copy(fsrc, fdst, length=0):
            fdst.write(b"PARCIAL")
            raise OSError("corte simulado")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "origen.bin"
            src.write_bytes(b"contenido nuevo completo")
            dest = base / "destino.bin"
            dest.write_bytes(b"contenido previo")

            with mock.patch("shutil.copyfileobj", flaky_copy):
                with self.assertRaises(OSError):
                    atomic_copy_file(src, dest)

            self.assertEqual(dest.read_bytes(), b"contenido previo")
            leftovers = [
                p.name for p in base.iterdir()
                if p.name.startswith(".atomic-")
            ]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
