"""Política de selección de tests para pytest (CI).

- Centraliza el marcador ``slow`` por nombre de módulo/clase: los
  ficheros de tests NO importan pytest y siguen funcionando con
  ``python -m unittest discover`` (que ignora este fichero).
- Fija ``QT_QPA_PLATFORM=offscreen`` si el entorno no dice otra cosa.
- ``slow`` = integración pesada o frágil en paralelo: procesos hijo
  con ``spawn`` (carísimos sin fork en Windows), backend multimedia
  real y generación de clips con ffmpeg, validación de packaging y
  tests que usan nombres globales fijos (socket single-instance),
  inseguros con ``pytest-xdist -n N``.
- Gate rápido (bloqueante): ``pytest tests -m "not slow" -n 4``
- Suite lenta (informativa): ``pytest tests -m "slow"`` en serie.
- Fixture autouse ``_flush_deleted_widgets``: vacía los ``deleteLater``
  pendientes y recoge basura tras cada test. Sin esto, los widgets de
  tests anteriores se acumulan como zombis en el worker xdist y la
  primera ``apply_theme`` posterior (setStyle/setStyleSheet sobre
  cientos de top-levels) tarda minutos o parece colgada (medido:
  62 top-levels -> ``apply_theme`` 47 s; tras vaciar, 11 -> 0,0 s).
  Con ``unittest discover`` este fichero se ignora y no hay fixture;
  la suite unittest corre en serie y no acumula igual.
"""

from __future__ import annotations

import gc
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Módulos enteros fuera del gate rápido.
SLOW_MODULES = frozenset({
    # Multiproceso real con spawn (sin fork en Windows cada hijo
    # levanta un intérprete completo) + barreras de hasta 60 s.
    "test_vault_p2",
    "test_tmdb_cache_p1",
    # Backend multimedia real + generación de clips con ffmpeg.
    "test_resume_sync",
    # Validación del bundle empaquetado, no lógica de la app.
    "test_about_attribution",
    # Stress con cientos de placeholders (documenta un SIGABRT del
    # wheel cp310): útil en serie, ruido en paralelo.
    "test_placeholder_stress",
})

# (módulo, clase) fuera del gate rápido. El resto del fichero sí corre.
SLOW_CLASSES = frozenset({
    # Reproductor con backend/clips reales.
    ("test_player_widget", "RealBackendFormatTests"),
    ("test_player_widget", "OcioPlayerIntegrationTests"),
    ("test_player_widget", "H1OpenPreservesProgressTests"),
    ("test_player_widget", "H2NoZeroOverwriteTests"),
    ("test_player_widget", "H6StopRestartsVolverKeepsTests"),
    ("test_player_widget", "H4RapidSwitchTests"),
    ("test_resume_sync", "RealBackendCycleTests"),
    ("test_resume_sync", "LongClipEvidenceTests"),
    # Nombre global fijo (devhub-single-instance): dos workers xdist
    # en paralelo colisionarían al escuchar el mismo socket.
    ("test_tray_singleinstance", "SingleInstanceTests"),
})


def _module_and_class(nodeid: str) -> tuple[str, str]:
    """("tests/test_x.py::Clase::test", ) -> ("test_x", "Clase")."""
    parts = nodeid.split("::")
    module = parts[0].rsplit("/", 1)[-1]
    if module.endswith(".py"):
        module = module[:-3]
    cls = parts[1] if len(parts) > 2 else ""
    return module, cls


@pytest.fixture(autouse=True)
def _flush_deleted_widgets():  # type: ignore[no-untyped-def]
    """Vacía widgets con deleteLater pendiente tras cada test.

    También restaura stylesheet/fuente/paleta capturados al inicio
    del test: ``apply_theme`` es estado global de la QApplication y
    un test que deja la densidad compacta cambia alturas/métricas de
    widgets en los siguientes tests del mismo worker (fallo
    intermitente por orden, p. ej. altura de botones del rail).
    Capturar al inicio preserva lo aplicado en setUpClass/setup.
    """
    _snap = None
    try:
        from PySide6.QtWidgets import QApplication

        _app0 = QApplication.instance()
        if _app0 is not None:
            from PySide6.QtGui import QFont, QPalette

            _snap = (
                str(_app0.styleSheet()),
                QFont(_app0.font()),
                QPalette(_app0.palette()),
            )
    except Exception:
        _snap = None
    yield
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return
        for _ in range(3):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            gc.collect()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
        if _snap is not None:
            try:
                app.setStyleSheet(_snap[0])
                app.setFont(_snap[1])
                app.setPalette(_snap[2])
            except Exception:
                pass
    except Exception:
        pass


def pytest_collection_modifyitems(items) -> None:  # type: ignore[no-untyped-def]
    for item in items:
        module, cls = _module_and_class(item.nodeid)
        if module in SLOW_MODULES or (module, cls) in SLOW_CLASSES:
            item.add_marker("slow")
