"""Main window: custom title bar, tabs and background monitor lifecycle."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QMainWindow,
    QSizeGrip,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.config import load_config
from core.monitor import MonitorThread
from ui.dashboard_tab import DashboardTab
from ui.ocio_tab import OcioTab
from ui.tasks_tab import TasksTab
from ui.vault_tab import VaultTab
from ui.widgets import TitleBar


class MainWindow(QMainWindow):
    """Application shell that hosts Dashboard, Tasks, Vault and Ocio tabs."""

    def __init__(self, config: dict[str, Any] | None = None):
        super().__init__()
        self.config = config if isinstance(config, dict) else load_config()
        if not isinstance(self.config.get("close_to_tray"), bool):
            self.config["close_to_tray"] = True
        self._shutting_down = False
        self._tray = None
        self._tray_hint_shown = bool(self.config.get("tray_hint_shown", False))

        window_config = self.config.get("window")
        if not isinstance(window_config, dict):
            window_config = {}
        width = self._as_int(window_config.get("width"), 950)
        height = self._as_int(window_config.get("height"), 680)
        min_width = self._as_int(window_config.get("min_width"), 850)
        min_height = self._as_int(window_config.get("min_height"), 600)

        self.setWindowTitle("devhub - Developer Hub")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.resize(width, height)
        self.setMinimumSize(min_width, min_height)

        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.title_bar = TitleBar(self)
        outer.addWidget(self.title_bar)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(False)
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        outer.addWidget(self.tabs, 1)

        self.dashboard_tab = DashboardTab()
        self.tasks_tab = TasksTab(config=self.config)
        self.vault_tab = VaultTab()
        self.ocio_tab = OcioTab(config=self.config)
        self.tabs.addTab(self.dashboard_tab, "Dashboard")
        self.tabs.addTab(self.tasks_tab, "Tareas")
        self.tabs.addTab(self.vault_tab, "Bóveda")
        self.tabs.addTab(self.ocio_tab, "Ocio")

        self._tasks_tab_index = self.tabs.indexOf(self.tasks_tab)
        self.tasks_tab.unread_changed.connect(self._update_tasks_badge)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tasks_tab.start()

        interval = self._as_int(self.config.get("monitor_interval_ms"), 1500)
        self.monitor_thread = MonitorThread(interval_ms=interval, parent=self)
        self.dashboard_tab.set_monitor_thread(self.monitor_thread)
        self.monitor_thread.start()

        self._size_grip = QSizeGrip(self)
        self._size_grip.setFixedSize(16, 16)
        self._size_grip.setStyleSheet("background: transparent;")

        self._center_on_screen()
        self.setup_tray()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._size_grip.move(self.width() - 18, self.height() - 18)
        self._size_grip.raise_()

    @staticmethod
    def _as_int(value: Any, fallback: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        frame = self.frameGeometry()
        frame.moveCenter(available.center())
        self.move(frame.topLeft())

    def _update_tasks_badge(self, unread: int) -> None:
        self.tabs.setTabText(
            self._tasks_tab_index,
            f"Tareas ({unread})" if unread > 0 else "Tareas",
        )

    def _on_tab_changed(self, index: int) -> None:
        if index == self._tasks_tab_index:
            self.tasks_tab.mark_seen()

    # ------------------------------------------------------------------
    # Bandeja / visibilidad
    # ------------------------------------------------------------------
    def setup_tray(self) -> None:
        """Crea la bandeja si el sistema la ofrece (llamar tras app exec)."""
        from ui.tray import attach_tray

        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return
        self._tray = attach_tray(self, app)

    @property
    def tray(self):  # type: ignore[no-untyped-def]
        return self._tray

    def start_minimized(self) -> None:
        """Arranque con --minimized: solo bandeja si existe, si no ventana."""
        if self._tray is not None and self._tray.is_visible():
            return  # quedarse en bandeja, sin mostrar ventana
        self.show()

    def show_from_external(self) -> None:
        """Mostrar y traer al frente (segunda instancia, clic en bandeja)."""
        self.show()
        self.raise_()
        self.activateWindow()

    def save_autostart_state(self, enabled: bool) -> None:
        """Persiste el estado de autostart en config.json (best-effort)."""
        try:
            from core.config import save_config

            self.config["start_on_boot"] = bool(enabled)
            save_config(self.config)
        except Exception:
            pass

    def _maybe_tray_hint(self) -> None:
        if self._tray is None or self._tray_hint_shown:
            return
        self._tray_hint_shown = True
        try:
            from core.config import save_config

            self.config["tray_hint_shown"] = True
            save_config(self.config)
        except Exception:
            pass
        from PySide6.QtWidgets import QMessageBox

        QMessageBox.information(
            self,
            "DevHub en segundo plano",
            "Cerrar la ventana minimiza DevHub a la bandeja del sistema.\n"
            "La aplicación sigue funcionando y puedes recuperarla desde el icono.\n\n"
            "Puedes cambiarlo en el menú de la bandeja "
            "(«Minimizar a la bandeja al cerrar») "
            "o salir del todo con «Salir completamente».",
        )

    def shutdown(self) -> None:
        """Stop background work and wipe plaintext secrets from memory."""
        if self._shutting_down:
            return
        self._shutting_down = True
        try:
            self.monitor_thread.stop()
        except RuntimeError:
            pass
        try:
            self.tasks_tab.cleanup()
        except RuntimeError:
            pass
        try:
            self.vault_tab.cleanup()
        except RuntimeError:
            pass
        try:
            self.ocio_tab.cleanup()
        except RuntimeError:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if (
            not self._shutting_down
            and self.config.get("close_to_tray", True)
            and self._tray is not None
            and self._tray.is_visible()
        ):
            event.ignore()
            self.hide()
            self._tray._sync_toggle_label()
            self._maybe_tray_hint()
            return
        self.shutdown()
        super().closeEvent(event)
