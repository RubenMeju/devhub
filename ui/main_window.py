"""Main window: custom title bar, tabs and background monitor lifecycle."""

from __future__ import annotations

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
        # Coordinador de cierre (TMDB + futuro ImagePipeline): el servicio
        # de imágenes se conecta de forma opcional vía
        # attach_image_pipeline() con contrato duck-typed
        # (is_empty/begin_drain/drained). Sin servicio conectado, el flujo
        # TMDB queda intacto (drained True por defecto).
        self._image_pipeline = None
        self._image_pipeline_drained = True
        self._tmdb_drained = True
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
        # Fase 2: atajos visibles en tooltips + nombre accesible global.
        self.tabs.setAccessibleName("Secciones principales de DevHub")
        try:
            self.tabs.setTabToolTip(
                self.tabs.indexOf(self.dashboard_tab), "Dashboard (Ctrl+1)"
            )
            self.tabs.setTabToolTip(
                self.tabs.indexOf(self.tasks_tab), "Actividad (Ctrl+2)"
            )
            self.tabs.setTabToolTip(
                self.tabs.indexOf(self.vault_tab), "Bóveda (Ctrl+3)"
            )
            self.tabs.setTabToolTip(
                self.tabs.indexOf(self.ocio_tab), "Ocio (Ctrl+4)"
            )
        except Exception:
            pass
        self._install_shortcuts()

        self._tasks_tab_index = self.tabs.indexOf(self.tasks_tab)
        self.tasks_tab.unread_changed.connect(self._update_tasks_badge)
        self._previous_tab_index = self.tabs.currentIndex()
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
                self._on_tmdb_drained,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            try:
                self.tmdb_workers.drained.connect(self._on_tmdb_drained)
            except RuntimeError:
                pass
        # Fase 4: el resumen del Dashboard navega sin operaciones extra.
        try:
            self.dashboard_tab.navigate_requested.connect(
                self._on_dashboard_navigate,
                Qt.ConnectionType.UniqueConnection,
            )
        except (TypeError, RuntimeError):
            try:
                self.dashboard_tab.navigate_requested.connect(
                    self._on_dashboard_navigate
                )
            except RuntimeError:
                pass
        self.tasks_tab.start()

        interval = self._as_int(self.config.get("monitor_interval_ms"), 1500)
        self.monitor_thread = MonitorThread(interval_ms=interval, parent=self)
        self.dashboard_tab.set_monitor_thread(self.monitor_thread)
        self.monitor_thread.start()

        # Unidades de almacenamiento: caché TTL propia, fuera del
        # ciclo de 1,5 s del monitor (ver core/drives_worker.py).
        from core.drives_worker import DrivesCache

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
                self.dashboard_tab.refresh_requested.connect(
                    self._on_dashboard_refresh_requested
                )
            except RuntimeError:
                pass
        # Primera carga de unidades al arrancar (una sola vez: el
        # Dashboard es la pestaña inicial y no dispara
        # currentChanged por sí solo).
        try:
            self.request_drives_refresh(force=True)
        except Exception:
            pass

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
        except Exception:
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
                shortcut.setContext(
                    Qt.ShortcutContext.WindowShortcut
                )
                shortcut.setAutoRepeat(False)
                try:
                    shortcut.setAccessibleName(f"Atajo {sequence}")
                except Exception:
                    pass
                try:
                    shortcut.activated.connect(slot)
                except Exception:
                    continue
                self._app_shortcuts.append(shortcut)
            self._shortcuts_installed = True
        except Exception:
            pass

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
        except Exception:
            pass

    def _refresh_current_tab(self) -> None:
        """Ctrl+R contextual: delega en la acción visible con su feedback.

        Nunca inicia operaciones pesadas silenciosas: cada rama llama a
        la misma acción que el botón correspondiente (con sus notas,
        guardas de concurrencia y confirmaciones). Sin pestaña
        reconocible, no hace nada.
        """
        try:
            current = self.tabs.currentWidget()
        except Exception:
            return
        try:
            if current is getattr(self, "ocio_tab", None):
                try:
                    self.ocio_tab._start_scan()
                except Exception:
                    pass
            elif current is getattr(self, "tasks_tab", None):
                try:
                    self.tasks_tab._refresh_opencode(manual=True)
                except Exception:
                    pass
                try:
                    self.tasks_tab._fetch_usage()
                except Exception:
                    pass
            elif current is getattr(self, "dashboard_tab", None):
                try:
                    self.dashboard_tab._request_update()
                except Exception:
                    pass
                try:
                    self.request_drives_refresh(force=True)
                except Exception:
                    pass
            elif current is getattr(self, "vault_tab", None):
                try:
                    self.vault_tab.sync_vault_view()
                except Exception:
                    pass
        except Exception:
            pass

    def _lock_vault_only(self) -> None:
        """Ctrl+L: bloquea la bóveda si está desbloqueada; nunca desbloquea."""
        try:
            unlocked = self.vault.is_unlocked
            if callable(unlocked):
                unlocked = unlocked()
            if not bool(unlocked):
                return
        except Exception:
            return
        try:
            self.vault_tab.lock_vault()
        except Exception:
            pass

    def _show_shortcuts_help(self) -> None:
        """F1: abre la ayuda de atajos (solo lectura, sin estado)."""
        try:
            from ui.shortcuts_help_dialog import show_shortcuts_help

            show_shortcuts_help(self)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Resumen del Dashboard (Fase 4: pasivo, sin operaciones)
    # ------------------------------------------------------------------
    def _on_dashboard_navigate(self, target: str) -> None:
        """Navega desde el resumen sin lanzar operaciones nuevas."""
        try:
            name = str(target or "")
        except Exception:
            return
        if name == "activity":
            self._goto_tab("tasks")
        elif name in ("vault", "ocio"):
            self._goto_tab(name)
        elif name == "storage":
            self.open_settings(show_maintenance=True)
        else:
            return

    def _refresh_dashboard_summary(self) -> None:
        """Recoge agregados ya disponibles y actualiza el resumen.

        Sin escaneos, sin sincronizaciones, sin workers y sin red: cada
        fuente se lee de forma defensiva y lo que falte queda como
        «No disponible» (lo decide ``refresh_summary`` con ``None``).
        Nunca lanza.
        """
        data: dict[str, str | None] = {}
        # Bóveda: estado + autobloqueo (memoria, sin E/S sensible).
        try:
            unlocked = getattr(self.vault, "is_unlocked", False)
            if callable(unlocked):
                unlocked = unlocked()
            state = "Desbloqueada" if bool(unlocked) else "Bloqueada"
            auto = ""
            try:
                auto = str(
                    self.vault_tab.autolock_label.text()
                    if hasattr(self.vault_tab, "autolock_label")
                    else ""
                ).strip()
            except Exception:
                auto = ""
            data["vault"] = f"{state}" + (f" · {auto}" if auto else "")
        except Exception:
            data["vault"] = None
        # Actividad: caché local (lectura de fichero, sin sync ni red).
        try:
            from core.opencode_cache import OpencodeCache

            cache = OpencodeCache()
            sessions, _error = cache.load_safe()
            count = len(sessions) if isinstance(sessions, dict) else 0
            try:
                synced = cache.synced_at()
            except Exception:
                synced = None
            text = f"{count} sesiones en caché"
            if synced:
                try:
                    from core.task_manager import parse_timestamp

                    moment = parse_timestamp(synced)
                    stamp = (
                        moment.astimezone().strftime("%d/%m %H:%M")
                        if moment is not None
                        else str(synced)
                    )
                    text += f" · sync {stamp}"
                except Exception:
                    pass
            data["activity"] = text
        except Exception:
            data["activity"] = None
        # Ocio: conteos ya cargados + continuar viendo del historial.
        try:
            ocio = self.ocio_tab
            movies = len(getattr(ocio.movies_grid, "_all_items", []) or [])
            series = len(getattr(ocio.series_grid, "_all_items", []) or [])
            text = f"{movies} películas · {series} series"
            continued: str | None = None
            try:
                from core.history_progress import movie_progress

                records = ocio._media_manager.get_history(limit=5000)
                pending = 0
                for record in records or []:
                    try:
                        state = movie_progress(
                            (record or {}).get("progress_ms"),
                            (record or {}).get("duration_ms"),
                            (record or {}).get("watched_at"),
                        ).get("state")
                    except Exception:
                        continue
                    if state == "en_progreso":
                        pending += 1
                continued = f"{pending} para continuar"
            except Exception:
                continued = None
            if continued is not None:
                text += f" · {continued}"
            data["ocio"] = text
        except Exception:
            data["ocio"] = None
        # Almacenamiento: suma local de ficheros (sin borrar ni mover).
        try:
            from core import storage_info

            info = storage_info.collect_storage_info()
            total = info.get("total_bytes")
            data["storage"] = (
                f"{storage_info.format_bytes(total)} en datos"
                if total is not None
                else None
            )
        except Exception:
            data["storage"] = None
        try:
            self.dashboard_tab.refresh_summary(data)
        except Exception:
            pass

    def request_drives_refresh(self, force: bool = False) -> None:
        """Pide unidades al DrivesCache (sirve caché o lanza un fetch).

        Nunca lanza; no duplica fetches en curso (lo guarda el
        propio ``DrivesCache``). No toca el MonitorThread.
        """
        try:
            cache = getattr(self, "drives_cache", None)
            if cache is not None:
                cache.request(force=bool(force))
        except Exception:
            pass

    def _on_drives_ready(self, drives: list) -> None:
        try:
            self.dashboard_tab.refresh_drives(drives if isinstance(drives, list) else [])
        except Exception:
            pass

    def _on_drives_failed(self, message: str) -> None:
        try:
            self.dashboard_tab.set_drives_error(str(message))
        except Exception:
            pass

    def _on_dashboard_refresh_requested(self) -> None:
        """«Actualizar ahora»: refresca las unidades junto al monitor."""
        try:
            self.request_drives_refresh(force=True)
        except Exception:
            pass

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

    def open_settings(self, show_maintenance: bool = False) -> None:
        """Abre el diálogo global de Ajustes (Multimedia + General).

        Fase 4: ``show_maintenance=True`` abre directamente la pestaña
        de Mantenimiento (usado por el resumen del Dashboard).
        """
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
            if show_maintenance:
                try:
                    dlg.show_maintenance()
                except Exception:
                    pass
            dlg.exec()
        except Exception:
            pass

    def _on_tab_changed(self, index: int) -> None:
        # Fase 3: al abandonar Ocio con reproducción activa, guardado
        # pasivo: persiste la posición sin detener, sin destruir la
        # sesión y sin conmutar el VideoOutput.
        try:
            previous = getattr(self, "_previous_tab_index", None)
            ocio_index = self.tabs.indexOf(self.ocio_tab)
            if previous == ocio_index and index != ocio_index:
                try:
                    self.ocio_tab.save_player_progress()
                except Exception:
                    pass
        except Exception:
            pass
        try:
            self._previous_tab_index = int(index)
        except Exception:
            pass
        if index == self._tasks_tab_index:
            self.tasks_tab.mark_seen()
        # Fase 4: al entrar al Dashboard, refrescar el resumen pasivo
        # (solo agregados disponibles; sin escaneos, syncs ni red).
        try:
            if index == self.tabs.indexOf(self.dashboard_tab):
                self._refresh_dashboard_summary()
                self.request_drives_refresh(force=False)
        except Exception:
            pass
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
                    stats = service.stats() if callable(
                        getattr(service, "stats", None)) else None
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
                if self.isMinimized():
                    try:
                        self.ocio_tab.save_player_progress()
                    except Exception:
                        pass
        except Exception:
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
