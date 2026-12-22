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

# NOTA (Fase 1 CI Windows): los imports pesados (PySide6, ui.main_window,
# core.*) NO van en el nivel de módulo. El ``devhub.exe --version`` del
# frozen windowed se colgaba en el CI: importaba toda la GUI (QtMultimedia
# incluido) antes de responder, y con ``sys.stdout`` inservible en un
# proceso sin consola. El CLI mínimo se resuelve primero, sin Qt.
def _cli_early_exit(argv: list[str]) -> int | None:
    """``--help``/``--version``: salida inmediata sin GUI ni imports Qt.

    Devuelve 0 si hay que salir, ``None`` para seguir el arranque normal.
    La escritura tolera ``sys.stdout`` ausente/roto (windowed frozen):
    intenta stdout y, si falla, el descriptor crudo; el código de
    salida es lo que valida el CI.
    """
    if "--help" in argv or "-h" in argv:
        text = (
            "devhub — centro multimedia y bóveda\n"
            "Uso: devhub [--minimized] [--help] [--version]\n"
        )
    elif "--version" in argv:
        try:
            from core.version import __version__ as _v
        except Exception:  # noqa: BLE001 - CLI temprano sin logger: fallback a «unknown»
            _v = "unknown"
        text = f"devhub {_v}\n"
    else:
        return None
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
    except Exception:  # noqa: BLE001 - CLI temprano sin logger: reintento por fd crudo
        try:
            os.write(1, text.encode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - stdout irrecuperable en windowed: salida por código
            pass
    return 0


def main() -> int:
    _early = _cli_early_exit(sys.argv)
    if _early is not None:
        return _early

    import logging as _logging

    from PySide6.QtWidgets import QApplication, QMessageBox

    from core.config import ensure_directories, load_config, sanitize_ui_settings
    from core.config_lock import ConfigError
    from core.platform_utils import is_windows, set_windows_app_id
    from core.singleinstance import SingleInstance, SingleInstanceBusy
    from ui.main_window import MainWindow
    from ui.theme import apply_theme

    _log = _logging.getLogger("devhub")
    ensure_directories()

    # Logging a fichero rotativo: sin esto, en el build windowed de
    # Windows los warnings solo existían en un stdout inservible.
    # Nunca debe impedir el arranque: cualquier fallo se ignora.
    try:
        import logging.handlers

        from core.config import DATA_DIR as _data_dir

        _level_name = os.environ.get("DEVHUB_LOG_LEVEL", "INFO").upper()
        _level = getattr(_logging, _level_name, _logging.INFO)
        _log.setLevel(_level)
        if not any(
            getattr(h, "_devhub_file", False) for h in _log.handlers
        ):
            _fh = _logging.handlers.RotatingFileHandler(
                _data_dir / "devhub.log",
                maxBytes=1_000_000,
                backupCount=3,
                encoding="utf-8",
            )
            _fh._devhub_file = True  # type: ignore[attr-defined]
            _fh.setLevel(_level)
            _fh.setFormatter(
                _logging.Formatter(
                    "%(asctime)s %(levelname)s %(name)s: %(message)s"
                )
            )
            _log.addHandler(_fh)
            _log.propagate = False
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.debug("main.py:main fallo ignorado: %r", exc)

    app = QApplication(sys.argv)
    app.setApplicationName("devhub")
    app.setApplicationDisplayName("devhub")
    app.setOrganizationName("devhub")
    if is_windows():
        set_windows_app_id("devhub.devhub")
    else:
        app.setDesktopFileName("devhub")
    try:
        from ui.tray import find_app_icon

        app.setWindowIcon(find_app_icon())
    except Exception as exc:  # pragma: no cover - icono cosmético  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.warning("window icon fallback: %r", exc)
    app.setQuitOnLastWindowClosed(False)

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

    # Fase 4: aplica el tema y la densidad guardados (saneados; si la
    # sección falta o es inválida se usa el oscuro cómodo por defecto).
    # Única aplicación del tema (evita doble setStyleSheet en arranque).
    try:
        _theme, _density = sanitize_ui_settings(config.get("ui"))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.warning("ui settings fallback a dark/comfortable: %r", exc)
        _theme, _density = "dark", "comfortable"
    try:
        apply_theme(app, _theme, _density)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.warning("apply_theme falló: %r", exc)

    minimized = "--minimized" in sys.argv

    # Instancia única antes de crear la ventana: la segunda instancia avisa
    # a la primera (mensaje "show") y termina sin mostrar nada.
    try:
        single = SingleInstance()
    except SingleInstanceBusy:
        try:
            sys.stderr.write("DevHub ya está en ejecución.\n")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            _log.debug("main.py:main fallo ignorado: %r", exc)
        return 0

    try:
        from ui.tmdb_worker_registry import TmdbWorkerRegistry

        worker_registry = TmdbWorkerRegistry(app)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.debug("main.py:main fallo ignorado: %r", exc)
        worker_registry = None
    try:
        window = MainWindow(config, vault=None, tmdb_store=None,
                            worker_registry=worker_registry)
    except Exception as exc:  # pragma: no cover - startup guard  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.debug("main.py:main fallo ignorado: %r", exc)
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
        window.start_maximized()
    window.start_update_checks()
    window.start_ocio_scan()
    code = app.exec()
    # Salida forzada del proceso: en el antiguo bundle cp310 el
    # intérprete empaquetado podía abortar con heap corrupto durante la
    # finalización de Python, DESPUÉS de un apagado por lo demás limpio
    # (workers drenados, bóveda/config/tareas sincronizadas: toda la
    # persistencia es atómica y síncrona). os._exit evita esa fase de GC
    # sin perder datos. No oculta fallos previos: solo se alcanza tras
    # un retorno limpio de app.exec(). (El spike F4 verificó salidas
    # limpias sin os._exit en cp312; su retirada irá tras validar el
    # bundle completo en CI.)
    try:
        sys.stdout.flush()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.debug("main.py:main fallo ignorado: %r", exc)
    try:
        sys.stderr.flush()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        _log.debug("main.py:main fallo ignorado: %r", exc)
    if code != 0:
        # Con error se conserva la finalización normal (traceback/atexit).
        return code
    os._exit(code)


if __name__ == "__main__":
    sys.exit(main())
