"""Main window: custom title bar, tabs and background monitor lifecycle."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QEvent, Qt, QTimer, qWarning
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
from core.scrobbler import ListenBrainzKeyStore
from core.tmdb_key_store import TmdbKeyStore
from ui.tmdb_worker_registry import TmdbWorkerRegistry
from core.vault_manager import VaultManager
from ui.dashboard_tab import DashboardTab
from ui.ocio_tab import OcioTab
from ui.tasks_tab import TasksTab
from ui.vault_tab import VaultTab
from ui.widgets import TitleBar

logger = logging.getLogger(__name__)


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
        self._tray: Any = None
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
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
        try:
            self.title_bar.minimize_requested.connect(self._on_title_minimize_requested)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback a clásico
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
            try:
                self.title_bar.btn_min.clicked.connect(self.showMinimized)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
        try:
            # «❐»: en modo compacto sale de él restaurando el estado
            # anterior; fuera, alterna maximizado (ver handler).
            self.title_bar.maximize_requested.connect(self._on_title_maximize_requested)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback a clásico
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
            try:
                self.title_bar.btn_max.clicked.connect(self.title_bar._toggle_maximize)
            except Exception as exc:  # noqa: BLE001 - nunca lanza
                logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)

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
                    "El TmdbKeyStore inyectado no está asociado al VaultManager compartido."
                )
            self.tmdb_store = tmdb_store
        else:
            self.tmdb_store = TmdbKeyStore(self.vault)
        # Token de ListenBrainz (misma bóveda, instancia compartida).
        self.scrobble_store = ListenBrainzKeyStore(self.vault)
        # Fase 2C (C3): registro de trabajadores con vida de aplicación.
        # Lo ideal es inyectarlo con padre QApplication (ver main.py);
        # sin inyección se crea uno local como degradado funcional.
        if worker_registry is not None:
            self.tmdb_workers = worker_registry
        else:
            self.tmdb_workers = TmdbWorkerRegistry(self)
        self._deferred_quit = False
        # Coordinador de cierre (TMDB + futuro ImagePipeline): el servicio
        # de imágenes se conecta de forma opcional vía
        # attach_image_pipeline() con contrato duck-typed
        # (is_empty/begin_drain/drained). Sin servicio conectado, el flujo
        # TMDB queda intacto (drained True por defecto).
        self._image_pipeline = None
        self._image_pipeline_drained = True
        self._tmdb_drained = True
        # Fase 2D.2-a: misma instancia compartida de TmdbKeyStore en
        # Ocio y Ajustes (sin crear otra dentro de VaultTab).
        self.vault_tab = VaultTab(vault=self.vault)
        self.ocio_tab = OcioTab(
            config=self.config,
            tmdb_store=self.tmdb_store,
            worker_registry=self.tmdb_workers,
            on_config_fresh=self._on_ocio_config_fresh,
            scrobble_store=self.scrobble_store,
        )
        self.tabs.addTab(self.dashboard_tab, "Dashboard")
        self.tabs.addTab(self.tasks_tab, "Actividad")
        self.tabs.addTab(self.vault_tab, "Bóveda")
        self.tabs.addTab(self.ocio_tab, "Ocio")
        # Fase 2: atajos visibles en tooltips + nombre accesible global.
        self.tabs.setAccessibleName("Secciones principales de DevHub")
        try:
            self.tabs.setTabToolTip(self.tabs.indexOf(self.dashboard_tab), "Dashboard (Ctrl+1)")
            self.tabs.setTabToolTip(self.tabs.indexOf(self.tasks_tab), "Actividad (Ctrl+2)")
            self.tabs.setTabToolTip(self.tabs.indexOf(self.vault_tab), "Bóveda (Ctrl+3)")
            self.tabs.setTabToolTip(self.tabs.indexOf(self.ocio_tab), "Ocio (Ctrl+4)")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
        self._install_shortcuts()

        self._tasks_tab_index = self.tabs.indexOf(self.tasks_tab)
        self.tasks_tab.unread_changed.connect(self._update_tasks_badge)
        self._previous_tab_index = self.tabs.currentIndex()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        # Indicador de escaneo en la pestaña Ocio (sin visitarla): la
        # señal la emite OcioTab en inicio/fin de cada escaneo.
        try:
            self.ocio_tab.scan_state_changed.connect(
                self._on_ocio_scan_state,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError, AttributeError):
            pass
        # Mini-reproductor musical global + panel compacto: viven bajo
        # las pestañas (visibles en todas) y solo aparecen con música
        # en curso. El dueño del QMediaPlayer sigue siendo OcioTab.
        self._compact_mode = False
        self._compact_prev_geometry = None
        self._compact_prev_minimum = None
        self._compact_prev_maximized = False
        self._music_last_payload: dict = {}
        self._build_music_players(outer)
        try:
            self.vault_tab.vaultStateChanged.connect(
                self.ocio_tab.on_vault_state_changed,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            self.vault_tab.vaultStateChanged.connect(self.ocio_tab.on_vault_state_changed)
        # Fase 2D.2-c: la clave TMDB se gestiona en Ajustes; al abrir el
        # diálogo se conecta su señal (solo bool) al refresco de Ocio.
        # La conexión vive lo que vive el diálogo (WA_DeleteOnClose).
        try:
            self.tmdb_workers.drained.connect(
                self._on_tmdb_drained,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            try:
                self.tmdb_workers.drained.connect(self._on_tmdb_drained)
            except RuntimeError:
                pass
        self.tasks_tab.start()

        interval = self._as_int(self.config.get("monitor_interval_ms"), 1500)
        self.monitor_thread = MonitorThread(interval_ms=interval, parent=self)
        self.dashboard_tab.set_monitor_thread(self.monitor_thread)
        # Arranque: la ventana aún no está visible → monitor inactivo;
        # showEvent lo reanuda al mostrarse el Dashboard.
        self._update_monitor_activity()
        self.monitor_thread.start()
        # Modo cine (FS + reproduciendo): el reproductor avisa vía
        # set_video_hd_mode() y aquí se PAUSA el monitor (y la sonda
        # de latencia) para no robar el hilo UI/CPU al decodificador;
        # al salir se reanuda todo.
        self._video_hd_mode = False
        # Fase C: sonda TCP opt-in (se crea en _refresh_network).
        self.latency_probe: Any = None

        # Unidades de almacenamiento: caché TTL propia, fuera del
        # ciclo de 1,5 s del monitor (ver ui/drives_worker.py).
        from ui.drives_worker import DrivesCache

        self.drives_cache = DrivesCache(parent=self)
        try:
            self.drives_cache.drives_ready.connect(
                self._on_drives_ready,
                Qt.ConnectionType.UniqueConnection,
            )
            self.drives_cache.drives_failed.connect(
                self._on_drives_failed,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                self.drives_cache.drives_ready.connect(self._on_drives_ready)
                self.drives_cache.drives_failed.connect(self._on_drives_failed)
            except RuntimeError:
                pass
        # «Actualizar ahora» refresca monitor y unidades.
        try:
            self.dashboard_tab.refresh_requested.connect(
                self._on_dashboard_refresh_requested,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                self.dashboard_tab.refresh_requested.connect(self._on_dashboard_refresh_requested)
            except RuntimeError:
                pass
        # «Ver en Actividad» del Dashboard: cambia de pestaña.
        try:
            self.dashboard_tab.activity_requested.connect(
                lambda: self._goto_tab("tasks"),
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                self.dashboard_tab.activity_requested.connect(lambda: self._goto_tab("tasks"))
            except RuntimeError:
                pass
        # Administrador de procesos mostrado/oculto: mantiene el monitor
        # activo aunque el Dashboard no sea la pestaña actual.
        try:
            self.dashboard_tab.process_manager_changed.connect(
                self._update_monitor_activity,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                self.dashboard_tab.process_manager_changed.connect(self._update_monitor_activity)
            except RuntimeError:
                pass
        # Meteorología: caché TTL propia (Open-Meteo, sin API key), fuera
        # del ciclo de 1,5 s del monitor y sin bloquear la GUI
        # (ver ui/weather_cache.py).
        from ui.weather_cache import WeatherCache

        self.weather_cache = WeatherCache(parent=self)
        try:
            self.weather_cache.weather_ready.connect(
                self._on_weather_ready,
                Qt.ConnectionType.UniqueConnection,
            )
            self.weather_cache.weather_failed.connect(
                self._on_weather_failed,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                self.weather_cache.weather_ready.connect(self._on_weather_ready)
                self.weather_cache.weather_failed.connect(self._on_weather_failed)
            except RuntimeError:
                pass
        try:
            self.dashboard_tab.weather_refresh_requested.connect(
                self._on_weather_refresh_requested,
                Qt.ConnectionType.UniqueConnection,
            )
        except (RuntimeError, TypeError):
            try:
                self.dashboard_tab.weather_refresh_requested.connect(
                    self._on_weather_refresh_requested
                )
            except RuntimeError:
                pass
        # Estado inicial de la tarjeta (visible/oculta + caché de disco);
        # si no hay ubicación configurada no se consulta nada.
        try:
            self._refresh_weather(force=False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
        # Primera carga de unidades al arrancar (una sola vez: el
        # Dashboard es la pestaña inicial y no dispara
        # currentChanged por sí solo).
        try:
            self.request_drives_refresh(force=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
        # Sonda de latencia TCP (Fase C, opt-in): solo si hay host.
        try:
            self._refresh_network()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)

        self._size_grip = QSizeGrip(self)
        self._size_grip.setFixedSize(16, 16)
        self._size_grip.setStyleSheet("background: transparent;")

        self._center_on_screen()
        self.setup_tray()
        # Sin escaneo aquí: la programación única y autoritativa la hace
        # main.py tras mostrar la ventana (start_ocio_scan). Programarla
        # también desde el constructor duplicaba el timer de arranque y
        # dejaba dos fuentes de verdad para el mismo disparo.

    # ------------------------------------------------------------------
    # Comprobación de actualizaciones (informativa, manual)
    # ------------------------------------------------------------------
    def setup_update_checker(self) -> None:
        """Crea el controlador de actualizaciones (llamar tras app exec)."""
        from ui.update_worker import UpdateController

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

    def start_ocio_scan(self) -> None:
        """Programa el escaneo de Ocio al abrir (no bloquea).

        Fuente única: main.py tras mostrar la ventana en el arranque, y
        show_from_external() al reabrir desde bandeja/segunda instancia.
        Respeta ``scan_on_startup`` dentro de OcioTab."""
        try:
            QTimer.singleShot(0, self._deferred_ocio_scan)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:start_ocio_scan fallo ignorado: %r", exc)

    def _deferred_ocio_scan(self) -> None:
        if getattr(self, "_shutting_down", False):
            return
        try:
            self.ocio_tab.maybe_start_scan_on_startup()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_deferred_ocio_scan fallo ignorado: %r", exc)

    def _on_ocio_scan_state(self, active: bool, _text: str = "") -> None:
        """Marca/desmarca la pestaña Ocio mientras escanea. Nunca lanza."""
        try:
            index = self.tabs.indexOf(self.ocio_tab)
            if index >= 0:
                self.tabs.setTabText(index, "Ocio ⟳" if active else "Ocio")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_ocio_scan_state fallo ignorado: %r", exc)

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

    # ------------------------------------------------------------------
    # Atajos de teclado (Fase 2: conjunto mínimo cerrado)
    # ------------------------------------------------------------------
    def _install_shortcuts(self) -> None:
        """Registra el conjunto mínimo de atajos (ver ``ui.shortcuts``).

        Conjunto cerrado: Ctrl+1..4 (pestañas), Ctrl+, (Ajustes), Ctrl+R
        (refresco contextual con feedback), Ctrl+L (solo bloquear),
        F1 (ayuda). Excluidos: Ctrl+K/búsqueda global, Ctrl+B, Ctrl+F.
        Sin ``?`` enlazado: F1 es la única vía a la ayuda.
        Idempotente y best-effort: nunca rompe el arranque.
        """
        try:
            from PySide6.QtGui import QKeySequence, QShortcut

            from ui.shortcuts import FORBIDDEN_SEQUENCES
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_install_shortcuts fallo ignorado: %r", exc)
            return
        if getattr(self, "_shortcuts_installed", False):
            return
        self._shortcuts_installed = False
        bindings: list[tuple[str, Any]] = [
            ("Ctrl+1", lambda: self._goto_tab("dashboard")),
            ("Ctrl+2", lambda: self._goto_tab("tasks")),
            ("Ctrl+3", lambda: self._goto_tab("vault")),
            ("Ctrl+4", lambda: self._goto_tab("ocio")),
            ("Ctrl+,", self.open_settings),
            ("Ctrl+R", self._refresh_current_tab),
            ("Ctrl+L", self._lock_vault_only),
            ("F1", self._show_shortcuts_help),
        ]
        self._app_shortcuts: list[Any] = []
        try:
            for sequence, slot in bindings:
                if sequence in FORBIDDEN_SEQUENCES:
                    continue
                shortcut = QShortcut(QKeySequence(sequence), self)
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                shortcut.setAutoRepeat(False)
                try:
                    shortcut.setAccessibleName(f"Atajo {sequence}")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_install_shortcuts fallo ignorado: %r", exc)
                try:
                    shortcut.activated.connect(slot)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_install_shortcuts fallo ignorado: %r", exc)
                    continue
                self._app_shortcuts.append(shortcut)
            self._shortcuts_installed = True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_install_shortcuts fallo ignorado: %r", exc)

    def _goto_tab(self, name: str) -> None:
        """Lleva el foco a una pestaña por nombre lógico (no-op si falta)."""
        mapping = {
            "dashboard": getattr(self, "dashboard_tab", None),
            "tasks": getattr(self, "tasks_tab", None),
            "vault": getattr(self, "vault_tab", None),
            "ocio": getattr(self, "ocio_tab", None),
        }
        tab = mapping.get(name)
        if tab is None:
            return
        try:
            self.tabs.setCurrentWidget(tab)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_goto_tab fallo ignorado: %r", exc)

    def _refresh_current_tab(self) -> None:
        """Ctrl+R contextual: delega en la acción visible con su feedback.

        Nunca inicia operaciones pesadas silenciosas: cada rama llama a
        la misma acción que el botón correspondiente (con sus notas,
        guardas de concurrencia y confirmaciones). Sin pestaña
        reconocible, no hace nada.
        """
        try:
            current = self.tabs.currentWidget()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
            return
        try:
            if current is getattr(self, "ocio_tab", None):
                try:
                    self.ocio_tab._start_scan()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
            elif current is getattr(self, "tasks_tab", None):
                try:
                    self.tasks_tab._refresh_opencode(manual=True)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
                try:
                    self.tasks_tab._fetch_usage()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
            elif current is getattr(self, "dashboard_tab", None):
                try:
                    self.dashboard_tab._request_update()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
                try:
                    self.request_drives_refresh(force=True)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
            elif current is getattr(self, "vault_tab", None):
                try:
                    self.vault_tab.sync_vault_view()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_refresh_current_tab fallo ignorado: %r", exc)

    def _lock_vault_only(self) -> None:
        """Ctrl+L: bloquea la bóveda si está desbloqueada; nunca desbloquea."""
        try:
            unlocked = self.vault.is_unlocked
            if callable(unlocked):
                unlocked = unlocked()
            if not bool(unlocked):
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_lock_vault_only fallo ignorado: %r", exc)
            return
        try:
            self.vault_tab.lock_vault()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_lock_vault_only fallo ignorado: %r", exc)

    def _show_shortcuts_help(self) -> None:
        """F1: abre la ayuda de atajos (solo lectura, sin estado)."""
        try:
            from ui.shortcuts_help_dialog import show_shortcuts_help

            show_shortcuts_help(self)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_show_shortcuts_help fallo ignorado: %r", exc)

    def request_drives_refresh(self, force: bool = False) -> None:
        """Pide unidades al DrivesCache (sirve caché o lanza un fetch).

        Nunca lanza; no duplica fetches en curso (lo guarda el
        propio ``DrivesCache``). No toca el MonitorThread.
        """
        try:
            cache = getattr(self, "drives_cache", None)
            if cache is not None:
                cache.request(force=bool(force))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:request_drives_refresh fallo ignorado: %r", exc)

    def _on_drives_ready(self, drives: list) -> None:
        try:
            self.dashboard_tab.refresh_drives(drives if isinstance(drives, list) else [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_drives_ready fallo ignorado: %r", exc)

    def _on_drives_failed(self, message: str) -> None:
        try:
            self.dashboard_tab.set_drives_error(str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_drives_failed fallo ignorado: %r", exc)

    def set_video_hd_mode(self, active: bool) -> None:
        """Suspende/reanuda el trabajo de fondo durante el modo cine.

        Lo llama el reproductor (vía ventana, duck-typed) en FS +
        Playing/Paused. Con vídeo activo el monitor se **pausa** (no
        recolecta, no emite, el dashboard no repinta) y la sonda de
        latencia se suspende: nada ajeno a la reproducción compite
        con el decodificador ni despierta al hilo UI. Al salir se
        reanuda todo. Idempotente. Nunca lanza.

        El nombre se conserva por compatibilidad con el reproductor y
        con los tests; el intervalo del monitor ya no se toca aquí
        (los cambios de Ajustes en caliente siguen aplicando vía
        `set_interval_ms` en `_realign_config_refs`, que respeta este
        modo).
        """
        try:
            active = bool(active)
            if bool(getattr(self, "_video_hd_mode", False)) == active:
                return
            self._video_hd_mode = active
            thread = getattr(self, "monitor_thread", None)
            if thread is not None:
                try:
                    thread.set_paused(active)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:set_video_hd_mode fallo ignorado: %r", exc)
                    # Hilos antiguos sin set_paused (tests/stubs):
                    # degradar a la vieja relajación de cadencia.
                    try:
                        if active:
                            thread.set_interval_ms(5000)
                        else:
                            base = self._as_int(self.config.get("monitor_interval_ms"), 1500)
                            thread.set_interval_ms(base)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/main_window.py:set_video_hd_mode fallo ignorado: %r", exc)
            probe = getattr(self, "latency_probe", None)
            if probe is not None:
                try:
                    if active:
                        probe.pause()
                    else:
                        probe.resume()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:set_video_hd_mode fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:set_video_hd_mode fallo ignorado: %r", exc)

    def _on_dashboard_refresh_requested(self) -> None:
        """«Actualizar ahora»: refresca las unidades junto al monitor."""
        try:
            self.request_drives_refresh(force=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/main_window.py:_on_dashboard_refresh_requested fallo ignorado: %r", exc
            )
        try:
            self._refresh_weather(force=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/main_window.py:_on_dashboard_refresh_requested fallo ignorado: %r", exc
            )

    # ------------------------------------------------------------------
    # Meteorología (Open-Meteo, pasiva: la tarjeta solo pinta)
    # ------------------------------------------------------------------
    def _weather_prefs(self) -> tuple:
        """Lee y sanea la sección ``weather`` (con valores por defecto)."""
        try:
            from core.config import sanitize_weather_settings

            return sanitize_weather_settings(self.config.get("weather"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_weather_prefs fallo ignorado: %r", exc)
            return (False, "", None, None, 30, True, True, True, True)

    def _net_prefs(self) -> tuple[bool, str, int]:
        """Lee y sanea la sección ``network`` (opt-in, off por defecto)."""
        try:
            from core.config import sanitize_network_settings

            return sanitize_network_settings(self.config.get("network"))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_net_prefs fallo ignorado: %r", exc)
            return (False, "", 443)

    def _refresh_network(self) -> None:
        """Arranca/para la sonda TCP según Ajustes. Nunca lanza ni conecta
        si el opt-in está desactivado o no hay host."""
        try:
            enabled, host, port = self._net_prefs()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_refresh_network fallo ignorado: %r", exc)
            enabled, host, port = False, "", 443
        old = getattr(self, "latency_probe", None)
        try:
            if old is not None:
                old.stop()
        except (RuntimeError, AttributeError):
            pass
        self.latency_probe = None
        if not enabled or not host:
            try:
                self.dashboard_tab.set_latency(None, False)
            except (RuntimeError, AttributeError):
                pass
            return
        try:
            from ui.latency_probe import LatencyProbe

            probe = LatencyProbe(host, int(port), parent=self)
            probe.latency_ready.connect(self._on_latency_ready)
            self.latency_probe = probe
            probe.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_refresh_network fallo ignorado: %r", exc)
            try:
                self.dashboard_tab.set_latency(None, False)
            except (RuntimeError, AttributeError):
                pass

    def _on_latency_ready(self, ms: object) -> None:
        """Pinta la latencia (float ms o None). Nunca lanza."""
        try:
            value: float | None = None
            if ms is not None:
                value = float(ms)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            value = None
        try:
            self.dashboard_tab.set_latency(value, True)
        except (RuntimeError, AttributeError):
            pass

    def _paint_weather_state(self) -> None:
        """Pinta el estado de la tarjeta sin generar tráfico de red.

        La tarjeta es siempre visible: desactivada → aviso informativo;
        sin ubicación → aviso de configuración; con últimos datos → se
        muestran junto a la próxima actualización prevista. Nunca lanza.
        """
        enabled, place, lat, lon, minutes, _update_on_open, show_p, show_h, show_w = (
            self._weather_prefs()
        )
        try:
            self.dashboard_tab.set_weather_visible(True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
        try:
            self.dashboard_tab.set_weather_fields(show_p, show_h, show_w)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
        if not enabled:
            try:
                self.dashboard_tab.set_weather_disabled()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
            return
        cache = getattr(self, "weather_cache", None)
        if cache is None:
            return
        try:
            cache.set_ttl(minutes * 60)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
        if lat is None or lon is None:
            try:
                cache.clear_location()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
            try:
                self.dashboard_tab.set_weather_no_location()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
            return
        try:
            cache.set_location(lat, lon, place)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
        try:
            last = cache.last_snapshot()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
            last = None
        if isinstance(last, dict):
            try:
                age = cache.last_age_s()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
                age = None
            remaining: int | None = None
            try:
                if age is not None:
                    remaining = max(0, int(round(minutes - age / 60.0)))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
                remaining = None
            try:
                self.dashboard_tab.set_weather_snapshot(
                    last, from_cache=True, next_update_min=remaining
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)
        else:
            try:
                self.dashboard_tab.set_weather_loading()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_paint_weather_state fallo ignorado: %r", exc)

    def _refresh_weather(self, force: bool = False) -> None:
        """Pinta el estado y, si procede, pide datos (sirve caché o un fetch).

        Desactivada → solo aviso informativo, cero red (abandona el fetch
        en curso si lo hay). Activada sin ubicación → aviso, sin red.
        Nunca lanza; nunca duplica fetches (lo guarda ``WeatherCache``).
        """
        enabled, _place, lat, lon, _minutes, _u, _p, _h, _w = self._weather_prefs()
        try:
            self._paint_weather_state()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_refresh_weather fallo ignorado: %r", exc)
        if not enabled or lat is None or lon is None:
            if not enabled:
                # No dejar un fetch huérfano pintando datos tras desactivar.
                try:
                    cache = getattr(self, "weather_cache", None)
                    if cache is not None:
                        cache.abandon()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_refresh_weather fallo ignorado: %r", exc)
            return
        try:
            cache = getattr(self, "weather_cache", None)
            if cache is None:
                return
            cache.request(force=bool(force))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_refresh_weather fallo ignorado: %r", exc)

    def _on_weather_ready(self, snapshot: dict) -> None:
        try:
            cache = getattr(self, "weather_cache", None)
            from_cache = True
            if cache is not None:
                try:
                    from_cache = not bool(cache.is_fetching)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_on_weather_ready fallo ignorado: %r", exc)
            data = snapshot if isinstance(snapshot, dict) else None
            self.dashboard_tab.set_weather_snapshot(data, from_cache=from_cache)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_weather_ready fallo ignorado: %r", exc)

    def _on_weather_failed(self, message: str) -> None:
        try:
            self.dashboard_tab.set_weather_error(str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_weather_failed fallo ignorado: %r", exc)

    def _on_weather_refresh_requested(self, force: bool = False) -> None:
        """Reintento de la tarjeta o «Actualizar ahora» del Dashboard."""
        try:
            self._refresh_weather(force=bool(force))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_weather_refresh_requested fallo ignorado: %r", exc)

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

    def open_settings(
        self,
        show_maintenance: bool = False,
        initial_tab: str | None = None,
    ) -> None:
        """Abre el diálogo global de Ajustes desde cualquier sección.

        ``initial_tab`` permite abrir directamente una pestaña por nombre
        (p. ej. "Biblioteca", "Bóveda", "Mantenimiento"). Se conserva
        ``show_maintenance=True`` por compatibilidad.
        """
        try:
            from ui.settings_dialog import SettingsDialog
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
            return
        try:
            dlg = SettingsDialog(
                parent=self,
                config=self.config,
                ocio_tab=getattr(self, "ocio_tab", None),
                on_config_fresh=self._on_ocio_config_fresh,
                vault=getattr(self, "vault", None),
                tmdb_store=getattr(self, "tmdb_store", None),
                scrobble_store=getattr(self, "scrobble_store", None),
            )
            try:
                dlg.tmdbKeyStateChanged.connect(
                    self.ocio_tab.on_tmdb_key_state_changed,
                    Qt.ConnectionType.UniqueConnection,
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
                try:
                    dlg.tmdbKeyStateChanged.connect(self.ocio_tab.on_tmdb_key_state_changed)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
            dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            target = initial_tab or ("Mantenimiento" if show_maintenance else None)
            if target:
                try:
                    dlg.show_tab(target)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)
            dlg.exec()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:<módulo> fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Mini-reproductor musical global + modo compacto de la app.
    # MainWindow solo hospeda y reenvía intenciones a OcioTab (dueño
    # del reproductor y de la cola); nunca toca el QMediaPlayer.
    # ------------------------------------------------------------------
    def _ocio_call(self, name: str, *args: Any) -> None:
        try:
            tab = getattr(self, "ocio_tab", None)
            # Protocolo único del controlador primero (tabla explícita
            # de intenciones musicales); si no es musical, getattr.
            ctrl_fn = getattr(tab, "_music_ctrl", None)
            if callable(ctrl_fn):
                try:
                    if ctrl_fn().dispatch_intent(name, *args):
                        return
                except Exception as exc:  # noqa: BLE001 - cae a getattr abajo
                    logger.debug("ui/main_window.py: fallo ignorado %r", exc)
            fn = getattr(tab, name, None)
            if callable(fn):
                fn(*args)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_ocio_call fallo ignorado: %r", exc
            )

    def _expand_music_player(self) -> None:
        """«Abrir reproductor» desde la mini-barra: página Y pestaña Ocio.

        Igual que el ⤢ de la PiP (`_on_pip_restore_requested`): sin
        saltar a Ocio, el stack interno cambiaría tras una pestaña
        oculta y al volver la mini-barra duplicaría el transporte
        (la foto replayada envejece, en pausa no hay pushes nuevos).
        """
        self._ocio_call("_expand_player")
        self._goto_tab("ocio")

    def _wire_music_widget(self, widget: Any) -> None:
        # Cableado único (mini/compacto comparten helper con el
        # transporte Now Playing y la PiP). El dispatch es _ocio_call.
        try:
            from ui.music_mini_player import wire_music_intents

            wire_music_intents(
                widget,
                self._ocio_call,
                expand=self._expand_music_player,
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_wire_music_widget fallo ignorado: %r", exc
            )

    def _build_music_players(self, outer: Any) -> None:
        try:
            from ui.music_mini_player import MusicMiniPlayer

            self._music_mini: Any = MusicMiniPlayer(self, variant="mini")
            self._wire_music_widget(self._music_mini)
            outer.addWidget(self._music_mini)
            self._music_compact_panel: Any = MusicMiniPlayer(self, variant="compact")
            self._wire_music_widget(self._music_compact_panel)
            self._music_compact_panel.setVisible(False)
            outer.addWidget(self._music_compact_panel)
            try:
                self.ocio_tab.music_playback_changed.connect(
                    self._on_music_playback_state,
                    Qt.ConnectionType.UniqueConnection,
                )
            except (TypeError, RuntimeError, AttributeError):
                pass
            try:
                queue_sig = getattr(self.ocio_tab, "music_queue_changed", None)
                if queue_sig is not None:
                    queue_sig.connect(
                        self._on_music_queue_changed,
                        Qt.ConnectionType.UniqueConnection,
                    )
            except (TypeError, RuntimeError, AttributeError):
                pass
            try:
                pip_sig = getattr(self.ocio_tab, "pip_restore_requested", None)
                if pip_sig is not None:
                    pip_sig.connect(
                        self._on_pip_restore_requested,
                        Qt.ConnectionType.UniqueConnection,
                    )
            except (TypeError, RuntimeError, AttributeError):
                pass
            # Al cambiar de pestaña, reevaluar la mini-barra (en Ocio
            # con Now Playing abierto se oculta; en el resto, manda).
            # El handler reevalúa EN VIVO (pestaña + stack de Ocio): la
            # foto replayada puede venir congelada (en pausa no hay
            # pushes nuevos que la refresquen al volver a Ocio).
            try:
                # Sin UniqueConnection: con un callable (lambda) Qt la
                # rechaza en silencio y el cambio de pestaña no llegaría.
                self.tabs.currentChanged.connect(
                    lambda _i: self._on_music_playback_state(
                        dict(getattr(self, "_music_last_payload", {}) or {})
                    )
                )
            except (TypeError, RuntimeError, AttributeError):
                pass
            # Cambios INTERNOS de página en Ocio (reproductor <->
            # biblioteca): misma reevaluación en vivo aunque el puente
            # no empuje tras el cambio de stack.
            try:
                _stack = getattr(self.ocio_tab, "view_stack", None)
                if _stack is not None:
                    _stack.currentChanged.connect(
                        lambda _i: self._on_music_playback_state(
                            dict(getattr(self, "_music_last_payload", {}) or {})
                        )
                    )
            except (TypeError, RuntimeError, AttributeError):
                pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_build_music_players fallo ignorado: %r", exc
            )
            self._music_mini = None
            self._music_compact_panel = None

    def _pip_enabled(self) -> bool:
        try:
            from core.config import sanitize_player_pip

            media = (
                self.config.get("media")
                if isinstance(getattr(self, "config", None), dict)
                else None
            )
            raw = media.get("player_pip") if isinstance(media, dict) else None
            return sanitize_player_pip(raw)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_pip_enabled fallo ignorado: %r", exc
            )
            return True

    def _enter_pip(self) -> None:
        """Minimizar/ocultar sonando: miniatura flotante.

        Único gesto que abre la PiP: minimizar u ocultar la ventana
        con reproducción activa («—», taskbar, Super+Down o bandeja
        llegan todos aquí por ``changeEvent``/``closeEvent``). En modo
        compacto no abre nada: el panel Winamp ya es la mini-superficie
        visible y duplicarla en flotante solo crea dos controles.
        Cambiar de pestaña NO entra aquí (un vídeo se pausa y guarda).
        """
        try:
            if getattr(self, "_shutting_down", False) or getattr(self, "_deferred_quit", False):
                return
            if getattr(self, "_compact_mode", False):
                return
            if not self._pip_enabled():
                return
            enter = getattr(getattr(self, "ocio_tab", None), "enter_pip", None)
            if not callable(enter):
                return
            enter()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_enter_pip fallo ignorado: %r", exc
            )

    def _exit_pip(self, *, force: bool = False) -> None:
        """Retirar la miniatura cuando el vídeo vuelve a verse embebido.

        Sin ``force``, fuera de la pestaña Ocio la miniatura se queda:
        puede ser la de «minimicé la app viendo un vídeo» y mostrar la
        ventana en Dashboard no debe devolver la imagen a un widget
        oculto. La salida real llega al entrar en Ocio. Cerrar el
        reproductor y apagar Ajustes→off fuerzan vía
        ``ocio_tab.exit_pip()`` directo, no por aquí.
        """
        try:
            if (
                not force
                and not getattr(self, "_shutting_down", False)
                and not getattr(self, "_deferred_quit", False)
            ):
                tabs = getattr(self, "tabs", None)
                ocio = getattr(self, "ocio_tab", None)
                if tabs is not None and ocio is not None:
                    try:
                        if tabs.currentWidget() is not ocio:
                            return
                    except Exception as exc:  # noqa: BLE001 - sin guarda si falla
                        logger.debug("ui/main_window.py:_exit_pip guarda fallo ignorado: %r", exc)
            exit_pip = getattr(getattr(self, "ocio_tab", None), "exit_pip", None)
            if callable(exit_pip):
                exit_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug("ui/main_window.py:_exit_pip fallo ignorado: %r", exc)

    def _on_pip_restore_requested(self) -> None:
        """⤢ de cualquier PiP: ventana al frente y aterrizaje en Ocio.

        Antes esto era ``show_from_external``: con la ventana ya
        visible en Dashboard, ⤢ retiraba la miniatura (guarda de
        ``_exit_pip``) y el vídeo quedaba embebido en la pestaña
        oculta. Ahora se
        muestra la ventana si faltaba (la guarda de pestaña mantiene
        la PiP hasta aterrizar) y se salta a Ocio, cuya entrada
        dispara la salida de la PiP. El escaneo de reapertura solo
        corre si la ventana estaba oculta/minimizada.
        """
        try:
            if not self._window_can_show():
                return
            try:
                was_hidden = not self.isVisible() or self.isMinimized()
            except Exception as exc:  # noqa: BLE001 - cosmético: se asume visible
                logger.debug(
                    "ui/main_window.py:_on_pip_restore_requested estado fallo ignorado: %r", exc
                )
                was_hidden = False
            self._show_window_front()
            self._goto_tab("ocio")
            if was_hidden:
                self.start_ocio_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_pip_restore_requested fallo ignorado: %r", exc
            )

    def _on_title_minimize_requested(self) -> None:
        """«—» de la barra de título: con música activa, modo compacto.

        Esta es la ÚNICA entrada al reproductor compacto: encoge la
        app al panel Winamp en vez de minimizar. Sin música activa
        (o ya en compacto) minimiza clásico (``changeEvent`` → PiP
        flotante de vídeo si toca; la música no abre flotante, sigue
        sonando minimizada). La taskbar/Super+Down siempre minimizan
        clásico. Del compacto se sale con «❐» (ver abajo).
        """
        try:
            if (
                not getattr(self, "_compact_mode", False)
                and getattr(self, "_music_compact_panel", None) is not None
                and bool((getattr(self, "_music_last_payload", {}) or {}).get("active"))
            ):
                self.toggle_compact_mode()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_title_minimize_requested compacto fallo ignorado: %r", exc
            )
        try:
            self.showMinimized()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_title_minimize_requested minimizar fallo ignorado: %r", exc
            )

    def _on_title_maximize_requested(self) -> None:
        """«❐» de la barra de título (o doble clic en ella).

        En modo compacto es la única salida: restaura la ventana a
        su estado anterior (geometría y maximizada previos). Fuera
        de él, alterna maximizado clásico.
        """
        try:
            if getattr(self, "_compact_mode", False):
                self._exit_compact_mode()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_title_maximize_requested salir de compacto fallo ignorado: %r",
                exc,
            )
        try:
            if self.isMaximized():
                self.showNormal()
            else:
                self.showMaximized()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_title_maximize_requested fallo ignorado: %r", exc
            )
        try:
            _tb = getattr(self, "title_bar", None)
            if _tb is not None:
                _tb.sync_maximize_button()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_title_maximize_requested sync fallo ignorado: %r", exc
            )

    def _music_mini_enabled(self) -> bool:
        try:
            from core.config import sanitize_music_mini_player

            media = (
                self.config.get("media")
                if isinstance(getattr(self, "config", None), dict)
                else None
            )
            raw = media.get("music_mini_player") if isinstance(media, dict) else None
            return sanitize_music_mini_player(raw)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_music_mini_enabled fallo ignorado: %r", exc
            )
            return True

    def _music_now_playing_visible(self, data: dict) -> bool:
        """True si el transporte Now Playing está en pantalla AHORA.

        Se comprueba en vivo (pestaña actual + página del stack de
        Ocio): la foto ``now_playing`` del payload puede venir
        congelada de un push anterior — en pausa no hay pushes nuevos
        y al volver a Ocio un replay de foto vieja dejaría la
        mini-barra duplicando controles. Sin stack en vivo manda el
        payload, y ante error también (fail-closed en dirección a
        ocultar la mini si el payload dice Now Playing).
        """
        try:
            tabs = getattr(self, "tabs", None)
            ocio = getattr(self, "ocio_tab", None)
            if tabs is None or ocio is None:
                return bool((data or {}).get("now_playing"))
            if tabs.currentWidget() is not ocio:
                return False
            stack = getattr(ocio, "view_stack", None)
            page = getattr(ocio, "player_page", None)
            if stack is None or page is None:
                return bool((data or {}).get("now_playing"))
            return bool(stack.currentWidget() is page)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_music_now_playing_visible fallo ignorado: %r", exc
            )
            return bool((data or {}).get("now_playing"))

    def _on_music_playback_state(self, payload: dict) -> None:
        try:
            data = dict(payload) if isinstance(payload, dict) else {}
            self._music_last_payload = data
            # Sin música ya no hay nada que compactar: salir del modo
            # compacto (el panel no se auto-oculta jamás por estado
            # musical y quedaba visible y vacío tras Detener/EOF).
            # _exit_compact_mode re-replaya esta foto con _compact_mode
            # ya False, sin recursión.
            if getattr(self, "_compact_mode", False) and not data.get("active"):
                self._exit_compact_mode()
                return
            mini = getattr(self, "_music_mini", None)
            if mini is not None:
                _mini_was_visible = bool(mini.isVisible())
                if self._music_mini_enabled() and not getattr(self, "_compact_mode", False):
                    # Si Now Playing ya está en pantalla (pestaña Ocio
                    # visible y reproductor abierto), la mini-barra
                    # duplicaría portada y controles: se oculta hasta
                    # minimizar o cambiar de pestaña. La decisión se
                    # toma ANTES de aplicar la foto (suppress_auto_show)
                    # para no mostrar-then-ocultar ni un tick, y se
                    # reevalúa en vivo (stack real), no con la foto vieja.
                    hide_for_now_playing = self._music_now_playing_visible(data)
                    try:
                        mini.set_state(data, suppress_auto_show=hide_for_now_playing)
                    except TypeError:
                        # Superficie sin el kwarg (dobles de test viejos).
                        mini.set_state(data)
                    if hide_for_now_playing:
                        mini.setVisible(False)
                else:
                    mini.setVisible(False)
                # La franja que ocupaba la mini-barra debe repintarse al
                # ocultarla/mostrarla (si no, queda resto de la pestaña
                # anterior sobre Ocio al volver en pausa). Solo si la
                # visibilidad cambió de verdad: en modo audio esto
                # corre a 10 Hz y un update() global por tick era
                # repintado constante del widget central.
                try:
                    if bool(mini.isVisible()) != _mini_was_visible:
                        _cw = self.centralWidget()
                        if _cw is not None:
                            _cw.update()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logging.getLogger(__name__).debug(
                        "ui/main_window.py:_on_music_playback_state repintado fallo ignorado: %r",
                        exc,
                    )
            # Solo en modo compacto: fuera de él, set_state corría a
            # 10 Hz sobre un panel oculto (elisión/iconos/QSS) para
            # nada. toggle_compact_mode refresca foto+cola al entrar.
            panel = getattr(self, "_music_compact_panel", None)
            if panel is not None and getattr(self, "_compact_mode", False):
                panel.set_state(data)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_music_playback_state fallo ignorado: %r", exc
            )

    def _on_music_queue_changed(self, tracks: Any, pos: int) -> None:
        """Pinta la lista Winamp del panel compacto (cambios estructurales)."""
        try:
            # Fuera del modo compacto el panel está oculto: reconstruir
            # su lista en cada cambio era trabajo O(n) invisible.
            # toggle_compact_mode pinta la cola actual al entrar.
            if not getattr(self, "_compact_mode", False):
                return
            panel = getattr(self, "_music_compact_panel", None)
            setter = getattr(panel, "set_queue", None)
            if callable(setter):
                setter(list(tracks) if isinstance(tracks, (list, tuple)) else [], int(pos))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_on_music_queue_changed fallo ignorado: %r", exc
            )

    def _compact_saved_size(self) -> Any:
        """Tamaño recordado del modo compacto (QSettings), o None."""
        try:
            from PySide6.QtCore import QSettings

            raw = str(QSettings("DevHub", "DevHub").value("ocio/compact_size", "") or "")
            parts = raw.lower().split("x")
            if len(parts) != 2:
                return None
            width = max(340, min(900, int(parts[0].strip())))
            height = max(420, min(1100, int(parts[1].strip())))
            from PySide6.QtCore import QSize

            return QSize(width, height)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_compact_saved_size fallo ignorado: %r", exc
            )
            return None

    def toggle_compact_mode(self) -> None:
        """Toda la app ⇄ panel reproductor compacto (solo con música)."""
        try:
            if getattr(self, "_compact_mode", False):
                self._exit_compact_mode()
                return
            payload = getattr(self, "_music_last_payload", {}) or {}
            if not payload.get("active"):
                return
            panel = getattr(self, "_music_compact_panel", None)
            if panel is None:
                return
            self._compact_prev_geometry = self.geometry()
            self._compact_prev_minimum = self.minimumSize()
            self._compact_prev_maximized = bool(self.isMaximized())
            self._compact_mode = True
            self.tabs.setVisible(False)
            mini = getattr(self, "_music_mini", None)
            if mini is not None:
                mini.setVisible(False)
            panel.set_state(dict(payload))
            # Lista Winamp al entrar: foto actual de la cola de Ocio.
            try:
                ocio_q = getattr(self.ocio_tab, "_music_queue", None) or []
                ocio_pos = getattr(self.ocio_tab, "_music_queue_pos_int", None)
                panel.set_queue(
                    list(ocio_q),
                    int(ocio_pos()) if callable(ocio_pos) else -1,
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logging.getLogger(__name__).debug(
                    "ui/main_window.py:toggle_compact_mode fallo ignorado: %r", exc
                )
            panel.setVisible(True)
            # Maximizada (arranque habitual): el WM ignora el resize
            # mientras dure ese estado y la ventana quedaba maximizada
            # mostrando el panel (hasta varios «—» después). Salir
            # del maximizado ANTES de pedir el tamaño compacto.
            if getattr(self, "_compact_prev_maximized", False):
                try:
                    self.showNormal()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: el resize manda
                    logging.getLogger(__name__).debug(
                        "ui/main_window.py:toggle_compact_mode showNormal fallo ignorado: %r", exc
                    )
            self.setMinimumSize(340, 420)
            saved_size = self._compact_saved_size()
            if saved_size is not None:
                self.resize(saved_size)
            else:
                self.resize(400, 560)
            try:
                _tb = getattr(self, "title_bar", None)
                if _tb is not None:
                    _tb.sync_maximize_button()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
                logging.getLogger(__name__).debug(
                    "ui/main_window.py:toggle_compact_mode sync fallo ignorado: %r", exc
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:toggle_compact_mode fallo ignorado: %r", exc
            )

    def _exit_compact_mode(self) -> None:
        try:
            # Recordar el tamaño elegido en compacto (si sigue pequeño).
            try:
                if self.width() < 600:
                    from PySide6.QtCore import QSettings

                    QSettings("DevHub", "DevHub").setValue(
                        "ocio/compact_size",
                        f"{self.width()}x{self.height()}",
                    )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logging.getLogger(__name__).debug(
                    "ui/main_window.py:_exit_compact_mode fallo ignorado: %r", exc
                )
            self._compact_mode = False
            panel = getattr(self, "_music_compact_panel", None)
            if panel is not None:
                panel.setVisible(False)
            # Las pestañas vuelven DESPUÉS de restaurar tamaño/geometría
            # (abajo): mostrarlas a tamaño compacto fuerza dos pases de
            # layout con la mini-barra a destiempo.
            prev_min = getattr(self, "_compact_prev_minimum", None)
            if prev_min is not None:
                try:
                    self.setMinimumSize(prev_min)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logging.getLogger(__name__).debug(
                        "ui/main_window.py:_exit_compact_mode fallo ignorado: %r", exc
                    )
            if getattr(self, "_compact_prev_maximized", False):
                # Venía maximizada: restaurar el ESTADO (la geometría
                # guardada era el rect maximizado; setGeometry dejaba
                # una ventana normal gigante con el ❐ desincronizado).
                try:
                    self.showMaximized()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logging.getLogger(__name__).debug(
                        "ui/main_window.py:_exit_compact_mode fallo ignorado: %r", exc
                    )
            else:
                prev_geo = getattr(self, "_compact_prev_geometry", None)
                if prev_geo is not None:
                    try:
                        self.setGeometry(prev_geo)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logging.getLogger(__name__).debug(
                            "ui/main_window.py:_exit_compact_mode fallo ignorado: %r", exc
                        )
            try:
                _tb = getattr(self, "title_bar", None)
                if _tb is not None:
                    _tb.sync_maximize_button()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: cosmético
                logging.getLogger(__name__).debug(
                    "ui/main_window.py:_exit_compact_mode sync fallo ignorado: %r", exc
                )
            self.tabs.setVisible(True)
            # Restaurar la mini-barra según la última foto musical, por
            # el handler (con su guarda de duplicación en vivo): un
            # set_state directo la auto-mostraría junto al transporte
            # Now Playing si Ocio quedó delante al salir de compacto.
            payload = getattr(self, "_music_last_payload", {}) or {}
            self._on_music_playback_state(dict(payload))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logging.getLogger(__name__).debug(
                "ui/main_window.py:_exit_compact_mode fallo ignorado: %r", exc
            )

    def _update_monitor_activity(self, *_args: object) -> None:
        """Pausa el monitor cuando el Dashboard no está visible.

        Activo si la pestaña actual es Dashboard y la ventana está
        visible y no minimizada, o si el Administrador de procesos está
        abierto. Independiente de ``set_video_hd_mode`` (modo cine):
        ``MonitorThread`` combina ambas banderas. Nunca lanza.
        """
        try:
            thread = getattr(self, "monitor_thread", None)
            if thread is None:
                return
            dashboard = getattr(self, "dashboard_tab", None)
            dialog_open = False
            if dashboard is not None:
                try:
                    checker = getattr(dashboard, "is_process_manager_open", None)
                    if callable(checker):
                        dialog_open = bool(checker())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/main_window.py:_update_monitor_activity fallo ignorado: %r", exc
                    )
            on_dashboard = False
            try:
                tabs = getattr(self, "tabs", None)
                if tabs is not None and dashboard is not None:
                    on_dashboard = tabs.currentWidget() is dashboard
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_update_monitor_activity fallo ignorado: %r", exc)
            window_visible = True
            try:
                window_visible = bool(self.isVisible()) and not bool(self.isMinimized())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_update_monitor_activity fallo ignorado: %r", exc)
            active = dialog_open or (on_dashboard and window_visible)
            setter = getattr(thread, "set_inactive", None)
            if callable(setter):
                setter(not active)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_update_monitor_activity fallo ignorado: %r", exc)

    def _on_tab_changed(self, index: int) -> None:
        # Fase 3: al abandonar Ocio, guardado pasivo (la música sigue
        # con la mini-barra global, sin tocar). Con un VÍDEO sonando,
        # además se pausa y guarda (sin miniatura flotante: la PiP es
        # solo respuesta a minimizar/ocultar la ventana).
        try:
            previous = getattr(self, "_previous_tab_index", None)
            ocio_index = self.tabs.indexOf(self.ocio_tab)
            if previous == ocio_index and index != ocio_index:
                try:
                    self.ocio_tab.save_player_progress()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
                pause_fn = getattr(self.ocio_tab, "pause_video_and_save", None)
                if callable(pause_fn):
                    try:
                        pause_fn()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/main_window.py:_on_tab_changed pausa fallo ignorado: %r", exc
                        )
            elif index == ocio_index:
                # De vuelta en Ocio con la ventana a la vista: el vídeo
                # y la música vuelven embebidos (sin PiP flotando encima).
                # Se decide en vivo (`index` ES Ocio ahora), no con el
                # índice previo rastreado: si este se desincroniza, la
                # PiP musical quedaba sobre el reproductor duplicando
                # controles. Minimizada/oculta la PiP se queda (salir
                # aquí la dejaría sin salida visible).
                try:
                    if self.isVisible() and not self.isMinimized():
                        self._exit_pip()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
        try:
            self._previous_tab_index = int(index)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
        if index == self._tasks_tab_index:
            self.tasks_tab.mark_seen()
        # Al entrar al Dashboard, refrescar unidades y meteorología
        # (sin escaneos, syncs ni operaciones pesadas).
        try:
            if index == self.tabs.indexOf(self.dashboard_tab):
                self.request_drives_refresh(force=False)
                try:
                    _prefs = self._weather_prefs()
                    _update_on_open = bool(_prefs[5])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
                    _update_on_open = True
                if _update_on_open:
                    self._refresh_weather(force=False)
                else:
                    # Sin actualización automática: solo pinta el estado
                    # (cero red al entrar al Dashboard).
                    try:
                        self._paint_weather_state()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
        # Sincroniza Bóveda al seleccionarla: si el gestor ya está
        # desbloqueado (p. ej. diálogo inicial) la vista no debe seguir
        # mostrando «Desbloquear bóveda». Sin diálogos ni red.
        try:
            if index == self.tabs.indexOf(self.vault_tab):
                self.vault_tab.sync_vault_view()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)
        try:
            self._update_monitor_activity()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_tab_changed fallo ignorado: %r", exc)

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

    def start_maximized(self) -> None:
        """Arranque normal: mostrar la ventana maximizada."""
        self.showMaximized()
        try:
            self.title_bar.sync_maximize_button()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:start_maximized fallo ignorado: %r", exc)

    def start_minimized(self) -> None:
        """Arranque con --minimized: solo bandeja si existe, si no ventana."""
        if self._tray is not None and self._tray.is_visible():
            return  # quedarse en bandeja, sin mostrar ventana
        self.start_maximized()

    def _window_can_show(self) -> bool:
        """False durante el drenaje de apagado (H-2C-03)."""
        workers = getattr(self, "tmdb_workers", None)
        return not (
            getattr(self, "_deferred_quit", False) or (workers is not None and workers.is_draining)
        )

    def _show_window_front(self) -> None:
        # Antes de enseñar la ventana: retirar la miniatura PiP (el
        # VideoOutput vuelve al vídeo embebido sin parpadeo). Con la
        # pestaña fuera de Ocio, _exit_pip conserva la miniatura: el
        # vídeo aún no se ve embebido en ningún sitio.
        self._exit_pip()
        self.show()
        self.raise_()
        self.activateWindow()

    def show_from_external(self) -> None:
        """Mostrar y traer al frente (segunda instancia, clic en bandeja).

        H-2C-03: durante el drenaje de apagado no se reabre la ventana,
        para no permitir nuevos workers tras el vaciado.
        """
        if not self._window_can_show():
            return
        self._show_window_front()
        # Reabrir es "al abrir la aplicación" para el usuario: si el
        # proceso seguía en bandeja, los capítulos añadidos mientras
        # tanto solo aparecen re-escaneando. Dispara el mismo escaneo
        # de arranque (guardián anti-doble en OcioTab: no-op si ya hay
        # uno en curso o scan_on_startup está desactivado). También
        # recupera el caso de arranque con el disco aún sin montar.
        self.start_ocio_scan()

    def open_media_path(self, path: str) -> None:
        """Mostrar la ventana, saltar a Ocio y reproducir ``path``.

        Es el destino de «Abrir con DevHub» (arranque con ruta en argv
        o mensaje ``play:`` de una segunda instancia). Reutiliza el
        mismo camino que arrastrar un fichero sobre la app
        (``play_external_file``). Nunca lanza.
        """
        try:
            if not path or not self._window_can_show():
                return
            self._show_window_front()
            try:
                index = self.tabs.indexOf(self.ocio_tab)
                if index >= 0:
                    self.tabs.setCurrentIndex(index)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:open_media_path salto de pestaña falló: %r", exc)
            play = getattr(getattr(self, "ocio_tab", None), "play_external_file", None)
            if callable(play):
                play(str(path))
            self.start_ocio_scan()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:open_media_path fallo ignorado: %r", exc)

    def _realign_config_refs(self, fresh: dict) -> None:
        """M-1: alinea window/ocio/tasks al mismo objeto persistido."""
        self.config = fresh
        for _tab in ("ocio_tab", "tasks_tab"):
            try:
                getattr(self, _tab).config = fresh
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_realign_config_refs fallo ignorado: %r", exc)
        # La configuración meteorológica vive en el mismo objeto: aplica
        # visibilidad/ubicación/TTL (sirve caché; sin fetch si está al día).
        try:
            self._refresh_weather(force=False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_realign_config_refs fallo ignorado: %r", exc)
        # La sonda de latencia es opt-in: arranca/para según Ajustes.
        try:
            self._refresh_network()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_realign_config_refs fallo ignorado: %r", exc)
        # Intervalo del monitor: en vivo salvo en modo cine (allí el
        # hilo está pausado; el intervalo nuevo aplica al reanudar).
        try:
            thread = getattr(self, "monitor_thread", None)
            if thread is not None and not bool(getattr(self, "_video_hd_mode", False)):
                interval = self._as_int(fresh.get("monitor_interval_ms"), 1500)
                if interval > 0:
                    thread.set_interval_ms(interval)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_realign_config_refs fallo ignorado: %r", exc)

    def _on_ocio_config_fresh(self, fresh: dict) -> None:
        """M-1a: callback inyectado en OcioTab.

        Ocio notifica el objeto vigente tras cada persistencia (éxito o
        fallo con relectura); el propietario realinea las tres referencias
        para que no quede ninguna copia obsoleta en memoria.
        """
        try:
            self._realign_config_refs(fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_on_ocio_config_fresh fallo ignorado: %r", exc)

    def save_autostart_state(self, enabled: bool) -> bool:
        """Persiste autostart (update_config). Retorna False si falló.

        Ante fallo no se muta nada como guardado: las tres referencias se
        realinean al último estado persistido y el llamante (bandeja)
        restaura el visual y avisa. No informa éxito en falso.
        """
        try:
            from core.config import update_config

            _fresh, _res = update_config(lambda c: c.__setitem__("start_on_boot", bool(enabled)))
            self._realign_config_refs(_fresh)
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:save_autostart_state fallo ignorado: %r", exc)
            try:
                from core.config import load_config as _load

                self._realign_config_refs(_load())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:save_autostart_state fallo ignorado: %r", exc)
            return False

    def _maybe_tray_hint(self) -> None:
        if self._tray is None or self._tray_hint_shown:
            return
        self._tray_hint_shown = True
        try:
            from core.config import update_config

            _fresh, _res = update_config(lambda c: c.__setitem__("tray_hint_shown", True))
            self._realign_config_refs(_fresh)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:_maybe_tray_hint fallo ignorado: %r", exc)
            # M-1: no fingir guardado; realinear a disco y reintentar
            # en el próximo cierre (el diálogo informativo no afirma
            # persistencia).
            try:
                from core.config import load_config as _load

                self._realign_config_refs(_load())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/main_window.py:_maybe_tray_hint fallo ignorado: %r", exc)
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
        # Tampoco waitForDone() bloqueante en el hilo GUI.
        try:
            self.tmdb_workers.cancel_all()
        except RuntimeError:
            pass
        # ImagePipeline futuro (opcional, duck-typed): solo cancelación
        # cooperativa, sin esperas. Sin servicio conectado es no-op.
        try:
            service = getattr(self, "_image_pipeline", None)
            cancel = getattr(service, "cancel_all", None)
            if callable(cancel):
                cancel()
        except RuntimeError:
            pass
        try:
            self.monitor_thread.stop()
        except RuntimeError:
            pass
        try:
            cache = getattr(self, "drives_cache", None)
            if cache is not None:
                cache.shutdown()
        except RuntimeError:
            pass
        try:
            wcache = getattr(self, "weather_cache", None)
            if wcache is not None:
                wcache.shutdown()
        except RuntimeError:
            pass
        try:
            self.tasks_tab.cleanup()
        except RuntimeError:
            pass
        # Fase C: parar la sonda de latencia (cancelación limpia).
        try:
            probe = getattr(self, "latency_probe", None)
            if probe is not None:
                probe.stop()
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

    # --------------------------------------------------------------
    # Coordinador de cierre diferido (TMDB + futuro ImagePipeline)
    # --------------------------------------------------------------
    # Contrato duck-typed del servicio de imágenes (sin importarlo para
    # evitar dependencias circulares con componentes inexistentes):
    # - is_empty / isEmpty -> bool (sin trabajo pendiente)
    # - begin_drain() -> bool (True si ya vacío; inicia cancelación si no)
    # - cancel_all() (opcional, cooperativo, no bloqueante)
    # - drained: Signal emitida una sola vez al vaciarse en drenaje
    # El servicio vive con padre QApplication y sobrevive a MainWindow
    # durante el drenaje; MainWindow solo conserva una referencia fuerte.
    def attach_image_pipeline(self, service) -> object | None:
        """Conecta el futuro ImagePipelineService al coordinador de cierre.

        Sin servicio (None) el flujo TMDB queda intacto. Si se conecta
        durante un drenaje ya en curso, se incorpora a la espera.

        Idempotente para el mismo servicio: re-adjuntar el ya conectado
        es no-op (evita duplicar la conexión ``drained`` y, sobre todo,
        evita sustituir el servicio en drenaje por otro vacío que
        completaría el quit diferido con trabajo aún pendiente).
        """
        if service is not None and service is self._image_pipeline:
            return service
        self._image_pipeline = service
        if service is None:
            self._image_pipeline_drained = True
            return None
        self._image_pipeline_drained = self._service_is_empty(service)
        try:
            drained = getattr(service, "drained", None)
            if drained is not None:
                drained.connect(
                    self._on_image_pipeline_drained,
                    Qt.ConnectionType.UniqueConnection,
                )
        except (TypeError, RuntimeError):
            try:
                service.drained.connect(self._on_image_pipeline_drained)
            except (AttributeError, RuntimeError):
                pass
        if self._deferred_quit and not self._image_pipeline_drained:
            if self._begin_service_drain(service):
                self._image_pipeline_drained = True
                self._maybe_finish_deferred_quit()
            else:
                self._start_drain_diagnostics()
        return service

    @staticmethod
    def _service_is_empty(service) -> bool:
        if service is None:
            return True
        for attr in ("is_empty", "isEmpty"):
            try:
                value = getattr(service, attr, None)
            except (RuntimeError, AttributeError):
                continue
            if value is None:
                continue
            try:
                return bool(value() if callable(value) else value)
            except (RuntimeError, TypeError, ValueError):
                continue
        return True

    def _begin_service_drain(self, service) -> bool:
        """Inicia el drenaje cooperativo; True si ya está vacío."""
        if service is None:
            return True
        begin = getattr(service, "begin_drain", None)
        if callable(begin):
            try:
                return bool(begin())
            except RuntimeError:
                return True
        cancel = getattr(service, "cancel_all", None)
        if callable(cancel):
            try:
                cancel()
            except RuntimeError:
                pass
        return self._service_is_empty(service)

    def _on_tmdb_drained(self) -> None:
        self._tmdb_drained = True
        self._maybe_finish_deferred_quit()

    def _on_image_pipeline_drained(self) -> None:
        self._image_pipeline_drained = True
        self._maybe_finish_deferred_quit()

    def _maybe_finish_deferred_quit(self) -> None:
        if not self._deferred_quit:
            return
        if not getattr(self, "_tmdb_drained", True):
            return
        if not getattr(self, "_image_pipeline_drained", True):
            return
        self._finish_deferred_quit()

    def _start_drain_diagnostics(self) -> None:
        """Alarma no bloqueante a los 5s: registra estado y sigue esperando."""
        try:
            QTimer.singleShot(5000, self._log_drain_diagnostics)
        except RuntimeError:
            pass

    def _log_drain_diagnostics(self) -> None:
        if not getattr(self, "_deferred_quit", False):
            return  # ya terminó: no hay nada que diagnosticar
        parts: list[str] = []
        workers = getattr(self, "tmdb_workers", None)
        try:
            if workers is not None:
                parts.append(
                    f"tmdb_empty={bool(workers.is_empty)}"
                    f" draining={bool(getattr(workers, 'is_draining', False))}"
                    f" active={getattr(workers, 'active_count', '?')}"
                )
        except RuntimeError:
            pass
        service = getattr(self, "_image_pipeline", None)
        try:
            if service is not None:
                try:
                    stats = service.stats() if callable(getattr(service, "stats", None)) else None
                except (RuntimeError, TypeError, ValueError):
                    stats = None
                parts.append(
                    f"image_empty={self._service_is_empty(service)}"
                    f" stats={stats if stats is not None else '?'}"
                )
            else:
                parts.append("image=none")
        except RuntimeError:
            pass
        try:
            qWarning(f"devhub: drain diagnóstico (5s, sin bloqueo): {'; '.join(parts)}")
        except RuntimeError:
            pass

    def request_quit(self) -> None:
        """Salida diferida segura (Fase 2C, C3 + ImagePipeline).

        Si TMDB o ImagePipeline tienen trabajo pendiente, oculta la ventana
        e inicia el drenaje asíncrono de ambos (sin bloquear la GUI, sin
        waitForDone, sin terminate); el ``quit()`` definitivo llega cuando
        ambos emiten ``drained``. Sin trabajo pendiente, salida inmediata.
        Idempotente. Sin servicio de imágenes conectado, equivale al flujo
        TMDB anterior.
        """
        from PySide6.QtWidgets import QApplication

        if self._deferred_quit or self._shutting_down:
            return
        workers = getattr(self, "tmdb_workers", None)
        service = getattr(self, "_image_pipeline", None)
        tmdb_empty = self._service_is_empty(workers)
        # Compatibilidad: el registro TMDB expone is_empty como propiedad.
        try:
            if workers is not None:
                tmdb_empty = bool(workers.is_empty)
        except RuntimeError:
            tmdb_empty = True
        image_empty = self._service_is_empty(service)
        if tmdb_empty and image_empty:
            self.shutdown()
            app = QApplication.instance()
            if app is not None:
                try:
                    app.quit()
                except RuntimeError:
                    pass
            return
        self._deferred_quit = True
        self._tmdb_drained = bool(tmdb_empty)
        self._image_pipeline_drained = bool(image_empty)
        try:
            self.hide()
        except RuntimeError:
            pass
        self._start_drain_diagnostics()
        if not tmdb_empty and workers is not None:
            try:
                if workers.begin_drain():
                    self._tmdb_drained = True
            except RuntimeError:
                self._tmdb_drained = True
        if not image_empty and service is not None:
            if self._begin_service_drain(service):
                self._image_pipeline_drained = True
        self._maybe_finish_deferred_quit()

    def _finish_deferred_quit(self) -> None:
        """Completa el apagado diferido cuando ambos servicios drenaron."""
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

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().changeEvent(event)
        # Fase 3: minimizar guarda el progreso sin interrumpir la
        # reproducción (pasivo: sin detener ni destruir la sesión).
        try:
            if event.type() == QEvent.Type.WindowStateChange:
                # Mantener el icono de maximizar/restaurar sincronizado
                # también cuando el cambio viene del gestor de ventanas.
                try:
                    title_bar = getattr(self, "title_bar", None)
                    if title_bar is not None:
                        title_bar.sync_maximize_button()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/main_window.py:changeEvent fallo ignorado: %r", exc)
                if self.isMinimized():
                    try:
                        self.ocio_tab.save_player_progress()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/main_window.py:changeEvent fallo ignorado: %r", exc)
                    # Minimizada con algo sonando: miniatura flotante PiP.
                    self._enter_pip()
                elif self.isVisible():
                    # Restaurada (taskbar): retirar la miniatura.
                    self._exit_pip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:changeEvent fallo ignorado: %r", exc)
        try:
            if event.type() == QEvent.Type.WindowStateChange:
                self._update_monitor_activity()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:changeEvent fallo ignorado: %r", exc)

    def showEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)
        try:
            self._update_monitor_activity()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:showEvent fallo ignorado: %r", exc)

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().hideEvent(event)
        try:
            self._update_monitor_activity()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/main_window.py:hideEvent fallo ignorado: %r", exc)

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
            # Oculta a la bandeja con algo sonando: miniatura flotante.
            self._enter_pip()
            self.hide()
            self._tray._sync_toggle_label()
            self._maybe_tray_hint()
            return
        # Cierre real de ventana = salida de la aplicación: vía diferida
        # para no destruir hilos en marcha (C3). No se acepta el evento
        # aquí; request_quit oculta y el quit() llega al vaciarse.
        event.ignore()
        self.request_quit()
