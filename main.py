"""devhub entry point.

Initialises the Qt application, loads configuration and shows the main window.
"""

from __future__ import annotations

import sys
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from core.config import ensure_directories, load_config  # noqa: E402
from core.config_lock import ConfigError  # noqa: E402
from core.platform_utils import (  # noqa: E402
    is_windows,
    set_windows_app_id,
)
from core.singleinstance import SingleInstance, SingleInstanceBusy  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import apply_theme  # noqa: E402


def main() -> int:
    ensure_directories()

    app = QApplication(sys.argv)
    app.setApplicationName("devhub")
    app.setApplicationDisplayName("devhub")
    app.setOrganizationName("devhub")
    if is_windows():
        set_windows_app_id("devhub.devhub")
    else:
        app.setDesktopFileName("devhub")
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)

    try:
        config = load_config()
    except ConfigError as exc:
        QMessageBox.critical(
            None,
            "devhub — Configuración",
            "No se pudo cargar la configuración:\n"
            f"{exc}\n\n"
            "El archivo original se conserva sin cambios.",
        )
        return 1

    minimized = "--minimized" in sys.argv

    # Instancia única antes de crear la ventana: la segunda instancia avisa
    # a la primera (mensaje "show") y termina sin mostrar nada.
    try:
        single = SingleInstance()
    except SingleInstanceBusy:
        return 0

    try:
        from core.tmdb_worker_registry import TmdbWorkerRegistry

        worker_registry = TmdbWorkerRegistry(app)
    except Exception:
        worker_registry = None
    try:
        window = MainWindow(config, vault=None, tmdb_store=None,
                            worker_registry=worker_registry)
    except Exception as exc:  # pragma: no cover - startup guard
        QMessageBox.critical(
            None,
            "devhub",
            f"No se pudo iniciar la aplicación:\n{exc}",
        )
        return 1
    single.set_on_show(window.show_from_external)

    app.aboutToQuit.connect(window.shutdown)
    app.aboutToQuit.connect(single.release)
    if minimized:
        window.start_minimized()
    else:
        window.show()
    window.start_update_checks()
    code = app.exec()
    # Salida forzada del proceso: el intérprete empaquetado (PySide6 cp310,
    # Python 3.10 de Jammy) puede abortar con heap corrupto durante la
    # finalización de Python, DESPUÉS de un apagado por lo demás limpio
    # (workers drenados, bóveda/config/tareas sincronizadas: toda la
    # persistencia es atómica y síncrona). os._exit evita esa fase de GC
    # sin perder datos. No oculta fallos previos: solo se alcanza tras
    # un retorno limpio de app.exec().
    try:
        sys.stdout.flush()
    except Exception:
        pass
    try:
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code)


if __name__ == "__main__":
    sys.exit(main())
