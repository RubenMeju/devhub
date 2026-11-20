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
from core.tmdb_key_store import TmdbKeyStore
from core.tmdb_worker_registry import TmdbWorkerRegistry
from core.vault_manager import VaultManager
from ui.dashboard_tab import DashboardTab
from ui.ocio_tab import OcioTab
from ui.tasks_tab import TasksTab
from ui.vault_tab import VaultTab
from ui.widgets import TitleBar


class MainWindow(QMainWindow):
    """Application shell that hosts Dashboard, Activity, Vault and Ocio tabs."""

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        vault: VaultManager | None = None,
        tmdb_store: TmdbKeyStore | None = None,
        worker_registry: TmdbWorkerRegistry | None = None,
    ):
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
        try:
            self.title_bar.settings_requested.connect(self.open_settings)
        except Exception:
            pass

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(False)
        self.tabs.setTabPosition(QTabWidget.TabPosition.North)
        outer.addWidget(self.tabs, 1)

        self.dashboard_tab = DashboardTab()
        self.tasks_tab = TasksTab(config=self.config)
        # Fase 2B: una única instancia compartida de VaultManager y
        # TmdbKeyStore para Bóveda y Ocio (misma identidad, misma
        # autoridad de generación). Sin migraciones ni lecturas de
        # config TMDB aquí.
        if vault is not None:
            self.vault = vault
        elif tmdb_store is not None:
            self.vault = tmdb_store.vault
        else:
            self.vault = VaultManager()
        if tmdb_store is not None:
            if tmdb_store.vault is not self.vault:
                raise ValueError(
                    "El TmdbKeyStore inyectado no está asociado "
                    "al VaultManager compartido."
                )
            self.tmdb_store = tmdb_store
        else:
            self.tmdb_store = TmdbKeyStore(self.vault)
        # Fase 2C (C3): registro de trabajadores con vida de aplicación.
        # Lo ideal es inyectarlo con padre QApplication (ver main.py);
        # sin inyección se crea uno local como degradado funcional.
        if worker_registry is not None:
            self.tmdb_workers = worker_registry
        else:
            self.tmdb_workers = TmdbWorkerRegistry(self)
        self._deferred_quit = False
        # Fase 2D.2-a: misma instancia compartida de TmdbKeyStore en
        # Bóveda y Ocio (sin crear otra dentro de VaultTab).
        self.vault_tab = VaultTab(vault=self.vault, tmdb_store=self.tmdb_store)
        self.ocio_tab = OcioTab(
            config=self.config,
            tmdb_store=self.tmdb_store,
            worker_registry=self.tmdb_workers,
            on_config_fresh=self._on_ocio_config_fresh,
        )
        self.tabs.addTab(self.dashboard_tab, "Dashboard")
        self.tabs.addTab(self.tasks_tab, "Actividad")
        self.tabs.addTab(self.vault_tab, "Bóveda")
        self.tabs.addTab(self.ocio_tab, "Ocio")

        self._tasks_tab_index = self.tabs.indexOf(self.tasks_tab)
        self.tasks_tab.unread_changed.connect(self._update_tasks_badge)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        try:
            self.vault_tab.vaultStateChanged.connect(
                self.ocio_tab.on_vault_state_changed,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            self.vault_tab.vaultStateChanged.connect(
                self.ocio_tab.on_vault_state_changed
            )
        # Fase 2D.2-c: guardar/sustituir/eliminar clave refresca Ocio de
        # inmediato (solo bool de existencia; UniqueConnection sin duplicados).
        try:
            self.vault_tab.tmdbKeyStateChanged.connect(
                self.ocio_tab.on_tmdb_key_state_changed,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            self.vault_tab.tmdbKeyStateChanged.connect(
                self.ocio_tab.on_tmdb_key_state_changed
            )
        try:
            self.tmdb_workers.drained.connect(
                self._finish_deferred_quit,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            try:
                self.tmdb_workers.drained.connect(self._finish_deferred_quit)
            except RuntimeError:
                pass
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

    # ------------------------------------------------------------------
    # Comprobación de actualizaciones (informativa, manual)
    # ------------------------------------------------------------------
    def setup_update_checker(self) -> None:
        """Crea el controlador de actualizaciones (llamar tras app exec)."""
        from core.update_worker import UpdateController

        self.update_checker = UpdateController(self)
        self.update_checker.update_available.connect(self._on_update_available)
        self.update_checker.manual_result.connect(self._on_manual_update_result)

    def start_update_checks(self) -> None:
        """Programa la comprobación automática (no bloquea el arranque)."""
        checker = getattr(self, "update_checker", None)
        if checker is None:
            self.setup_update_checker()
            checker = self.update_checker
        checker.start_delayed()

    def check_updates_manual(self) -> None:
        """Comprobación bajo demanda (bandeja / Acerca de)."""
        checker = getattr(self, "update_checker", None)
        if checker is None:
            self.setup_update_checker()
            checker = self.update_checker
        checker.check_manual()

    def _on_update_available(self, info) -> None:  # type: ignore[no-untyped-def]
        from ui.update_dialog import UpdateDialog

        try:
            UpdateDialog(info, self).exec()
        except RuntimeError:
            pass

    def _on_manual_update_result(self, info) -> None:  # type: ignore[no-untyped-def]
        self._on_update_available(info)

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
            f"Actividad ({unread})" if unread > 0 else "Actividad",
        )

    def open_settings(self) -> None:
        """Abre el diálogo global de Ajustes (Multimedia + General)."""
        try:
            from ui.settings_dialog import SettingsDialog
        except Exception:
            return
        try:
            dlg = SettingsDialog(
                parent=self,
                config=self.config,
                ocio_tab=getattr(self, "ocio_tab", None),
                on_config_fresh=self._on_ocio_config_fresh,
            )
            dlg.exec()
        except Exception:
            pass

    def _on_tab_changed(self, index: int) -> None:
        if index == self._tasks_tab_index:
            self.tasks_tab.mark_seen()
        # Sincroniza Bóveda al seleccionarla: si el gestor ya está
        # desbloqueado (p. ej. diálogo inicial) la vista no debe seguir
        # mostrando «Desbloquear bóveda». Sin diálogos ni red.
        try:
            if index == self.tabs.indexOf(self.vault_tab):
                self.vault_tab.sync_vault_view()
        except Exception:
            pass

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
        """Mostrar y traer al frente (segunda instancia, clic en bandeja).

        H-2C-03: durante el drenaje de apagado no se reabre la ventana,
        para no permitir nuevos workers tras el vaciado.
        """
        workers = getattr(self, "tmdb_workers", None)
        if self._deferred_quit or (
            workers is not None and workers.is_draining
        ):
            return
        self.show()
        self.raise_()
        self.activateWindow()

    def _realign_config_refs(self, fresh: dict) -> None:
        """M-1: alinea window/ocio/tasks al mismo objeto persistido."""
        self.config = fresh
        for _tab in ("ocio_tab", "tasks_tab"):
            try:
                getattr(self, _tab).config = fresh
            except Exception:
                pass

    def _on_ocio_config_fresh(self, fresh: dict) -> None:
        """M-1a: callback inyectado en OcioTab.

        Ocio notifica el objeto vigente tras cada persistencia (éxito o
        fallo con relectura); el propietario realinea las tres referencias
        para que no quede ninguna copia obsoleta en memoria.
        """
        try:
            self._realign_config_refs(fresh)
        except Exception:
            pass

    def save_autostart_state(self, enabled: bool) -> bool:
        """Persiste autostart (update_config). Retorna False si falló.

        Ante fallo no se muta nada como guardado: las tres referencias se
        realinean al último estado persistido y el llamante (bandeja)
        restaura el visual y avisa. No informa éxito en falso.
        """
        try:
            from core.config import update_config

            _fresh, _res = update_config(
                lambda c: c.__setitem__("start_on_boot", bool(enabled))
            )
            self._realign_config_refs(_fresh)
            return True
        except Exception:
            try:
                from core.config import load_config as _load

                self._realign_config_refs(_load())
            except Exception:
                pass
            return False

    def _maybe_tray_hint(self) -> None:
        if self._tray is None or self._tray_hint_shown:
            return
        self._tray_hint_shown = True
        try:
            from core.config import update_config

            _fresh, _res = update_config(
                lambda c: c.__setitem__("tray_hint_shown", True)
            )
            self._realign_config_refs(_fresh)
        except Exception:
            # M-1: no fingir guardado; realinear a disco y reintentar
            # en el próximo cierre (el diálogo informativo no afirma
            # persistencia).
            try:
                from core.config import load_config as _load

                self._realign_config_refs(_load())
            except Exception:
                pass
            self._tray_hint_shown = False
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
        # El controlador de actualizaciones ignora callbacks tardíos.
        try:
            checker = getattr(self, "update_checker", None)
            if checker is not None:
                checker.stop()
        except RuntimeError:
            pass
        # Fase 2C: pedir cancelación cooperativa primero (no espera aquí;
        # el apagado diferido la gestiona). Nunca terminate().
        try:
            self.tmdb_workers.cancel_all()
        except RuntimeError:
            pass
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

    def request_quit(self) -> None:
        """Salida diferida segura (Fase 2C, C3).

        Si hay trabajadores TMDB activos, oculta la ventana e inicia el
        drenaje asíncrono (sin bloquear la GUI); el ``quit()`` definitivo
        llega vía ``drained``. Sin trabajadores, salida inmediata.
        Idempotente.
        """
        from PySide6.QtWidgets import QApplication

        if self._deferred_quit or self._shutting_down:
            return
        workers = getattr(self, "tmdb_workers", None)
        if workers is not None and not workers.is_empty:
            self._deferred_quit = True
            try:
                self.hide()
            except RuntimeError:
                pass
            if workers.begin_drain():
                self._finish_deferred_quit()
            return
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            try:
                app.quit()
            except RuntimeError:
                pass

    def _finish_deferred_quit(self) -> None:
        """Completa el apagado diferido cuando el registro queda vacío."""
        from PySide6.QtCore import QTimer

        if not self._deferred_quit:
            return
        self._deferred_quit = False  # consumir una sola vez (idempotente)
        self.shutdown()
        # Un turno de loop para que los deleteLater pendientes se entreguen
        # con el event loop aún vivo; después, quit() definitivo.
        try:
            QTimer.singleShot(0, self._quit_application_now)
        except RuntimeError:
            self._quit_application_now()

    def _quit_application_now(self) -> None:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            try:
                app.quit()
            except RuntimeError:
                pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self._shutting_down or self._deferred_quit:
            # Salida ya en curso: el quit() en vuelo viene acompañado por
            # Qt de un Close en los top-levels. Aceptar para no abortarlo:
            # request_quit() es no-op con estos flags y un ignore aquí
            # cancelaría el quit dejando la app colgada (nunca re-emitido).
            event.accept()
            return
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
        # Cierre real de ventana = salida de la aplicación: vía diferida
        # para no destruir hilos en marcha (C3). No se acepta el evento
        # aquí; request_quit oculta y el quit() llega al vaciarse.
        event.ignore()
        self.request_quit()
