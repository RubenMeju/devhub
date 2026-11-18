"""devhub entry point.

Initialises the Qt application, loads configuration and shows the main window.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from core.config import ensure_directories, load_config  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import apply_theme  # noqa: E402


def main() -> int:
    ensure_directories()
    config = load_config()

    app = QApplication(sys.argv)
    app.setApplicationName("devhub")
    app.setApplicationDisplayName("devhub")
    app.setOrganizationName("devhub")
    app.setDesktopFileName("devhub")
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)

    try:
        window = MainWindow(config)
    except Exception as exc:  # pragma: no cover - startup guard
        QMessageBox.critical(
            None,
            "devhub",
            f"No se pudo iniciar la aplicación:\n{exc}",
        )
        return 1

    app.aboutToQuit.connect(window.shutdown)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
