"""Diálogo «Acerca de» con información legal y de terceros.

Muestra versión de DevHub, licencia MIT, dependencias y aviso LGPL
de Qt/PySide6, con la ruta a los textos de licencia incluidos.
Sin enlaces ficticios: solo versiones detectadas en runtime y
ficheros reales del paquete o del repositorio.
"""

from __future__ import annotations

import logging

import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _candidate_roots() -> list[Path]:
    """Raíces donde pueden estar los materiales legales.

    1) Windows onedir congelado: junto al .exe (sys.executable), porque
       __file__ apunta al temporal _MEI y NO al directorio instalado.
       PyInstaller 6 mueve los datas a ``_internal``; se cubren ambas
       ubicaciones y ``sys._MEIPASS``.
    2) Repo / AppImage: junto al código (usr/src/devhub).
    """
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        roots.append(exe_dir)
        roots.append(exe_dir / "_internal")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
    roots.append(_PROJECT_ROOT)
    return roots


# Ficheros que el usuario debe poder leer en el paquete instalado.
# Todos los incluye la receta AppImage (usr/share/doc/devhub/ y
# usr/src/devhub/) y el spec Windows (junto al .exe, en licenses\ y docs\).
_LICENSE_FILES = (
    "LICENSE",
    "THIRD-PARTY-NOTICES.md",
    "licenses/LGPL-3.0-only.txt",
    "docs/BUILDING.md",
)


def find_legal_dir() -> Path:
    """Mejor candidata existente con los materiales legales."""
    for root in _candidate_roots():
        if (root / "LICENSE").is_file():
            return root
    return _candidate_roots()[-1]


def missing_legal_files() -> list[str]:
    """Ficheros legales ausentes en la mejor candidata (para diagnóstico)."""
    root = find_legal_dir()
    return [name for name in _LICENSE_FILES if not (root / name).is_file()]


def build_about_text() -> str:
    """Texto del Acerca de con versiones reales (sin HTML)."""
    from PySide6 import QtCore

    from core.version import __version__

    try:
        pyside_version: str = getattr(
            __import__("PySide6"), "__version__", "desconocida"
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/about.py:build_about_text fallo ignorado: %r", exc)
        pyside_version = "desconocida"
    try:
        qt_version: str = QtCore.qVersion()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/about.py:build_about_text fallo ignorado: %r", exc)
        qt_version = "desconocida"
    legal_dir = find_legal_dir()
    return (
        f"DevHub {__version__} — Developer Hub\n"
        "Licencia MIT (ver LICENSE).\n"
        "\n"
        "Terceros:\n"
        f"- Qt {qt_version} / PySide6 {pyside_version} "
        "(LGPL-3.0-only, a elección GPL).\n"
        "- psutil (BSD-3-Clause), cryptography (Apache-2.0 o BSD-3-Clause).\n"
        "\n"
        "Este producto utiliza la API de TMDB pero no está respaldado "
        "ni certificado por TMDB.\n"
        "Datos meteorológicos de Open-Meteo (https://open-meteo.com/).\n"
        "\n"
        "Aviso LGPL: este programa usa Qt/PySide6 bajo LGPL-3.0. "
        "Tienes derecho a obtener el código fuente correspondiente, "
        "sustituir la biblioteca y recibir copia de LGPL-3.0/GPL-3.0.\n"
        f"Textos incluidos en: {legal_dir}\n"
        "Detalle: THIRD-PARTY-NOTICES.md y docs/BUILDING.md "
        "(incluidos junto al programa)."
    )


def show_about(parent: Any = None, on_check_updates: Any = None) -> None:
    """Muestra el Acerca de (QMessageBox modal, sin side-effects).

    Si se pasa ``on_check_updates``, añade un botón «Buscar
    actualizaciones» que lo invoca al pulsarlo.
    """
    from PySide6.QtWidgets import QMessageBox

    from core.version import __version__

    box = QMessageBox(parent)
    box.setWindowTitle(f"Acerca de DevHub {__version__}")
    box.setText(build_about_text())
    check_btn = None
    if on_check_updates is not None:
        check_btn = box.addButton(
            "Buscar actualizaciones", QMessageBox.ButtonRole.ActionRole
        )
    box.addButton(QMessageBox.StandardButton.Close)
    box.exec()
    if check_btn is not None and box.clickedButton() is check_btn:
        try:
            on_check_updates()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/about.py:show_about fallo ignorado: %r", exc)
