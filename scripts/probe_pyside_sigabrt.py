#!/usr/bin/env python3
"""Sonda SIGABRT de PySide6 en CPython 3.10 (bug en requirements.txt).

Uso: QT_QPA_PLATFORM=offscreen <python> scripts/probe_pyside_sigabrt.py

Patron: emision de senal Qt->Python con True + disconnect(callable),
10.000 ciclos (la prueba que 6.11.3 supero y 6.12.0 no, segun el repo),
mas el patron secundario de pintura a volumen (setAlpha+setPen+drawLine).
Si el bug existe, el proceso muere con SIGABRT antes de imprimir
PROBE OK. Artefacto de regresion para revalidar cualquier pin nuevo
de PySide antes de distribuirlo (PoC 2026-12-21: 6.12.0 aborta en
cp310; 6.12.1 termina limpio en cp310 x3 y en cp312).
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore  # noqa: E402
from PySide6.QtCore import QObject, QCoreApplication, Signal  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402

import PySide6  # noqa: E402


def main() -> int:
    # PySide6 6.12.1 no expone PySide6.__version__ (AttributeError);
    # la versión de distribución sale de los metadatos del wheel.
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _dist_version

    try:
        _pyside_version = _dist_version("PySide6_Essentials")
    except PackageNotFoundError:
        _pyside_version = getattr(PySide6, "__version__", "desconocida")
    print(
        f"python={sys.version.split()[0]} PySide6={_pyside_version} "
        f"Qt={QtCore.qVersion()}",
        flush=True,
    )
    _app = QCoreApplication([])  # noqa: F841 - debe vivir todo el proceso

    class Emitter(QObject):
        ping = Signal(bool)

    emitter = Emitter()
    count = [0]

    def on_ping(value: bool) -> None:
        count[0] += 1
        assert value is True

    total = 10_000
    for i in range(total):
        emitter.ping.connect(on_ping)
        emitter.ping.emit(True)
        emitter.ping.disconnect(on_ping)
        if i % 2000 == 0:
            print(f"  ciclo {i} ok (count={count[0]})", flush=True)

    print(f"SURVIVED signals: {count[0]}/{total} emisiones con True", flush=True)

    img = QImage(64, 64, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    for _ in range(3000):
        color = QColor(255, 0, 0, 128)
        color.setAlpha(200)
        painter.setPen(color)
        painter.drawLine(0, 0, 10, 10)
    painter.end()
    print("SURVIVED paint: 3000 setAlpha+setPen+drawLine", flush=True)
    print("PROBE OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
