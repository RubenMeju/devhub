"""Bandeja del sistema (QSystemTrayIcon) para Linux y Windows.

Menú: Mostrar / Ocultar DevHub · Iniciar con el sistema (checkable,
refleja ``core.autostart``) · Salir completamente.

Sin bandeja disponible (``QSystemTrayIcon.isSystemTrayAvailable()`` falso)
retorna None y la app funciona en modo ventana clásico.
"""

from __future__ import annotations

import logging

from pathlib import Path
from typing import Any

from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from core import autostart
from core.notifications import set_tray_notifier

logger = logging.getLogger(__name__)
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_ICON_SVG = _PROJECT_ROOT / "assets" / "devhub.svg"
_ICON_PNG_SIZES = (256, 128, 64, 48, 32, 16)
# Compat: rutas históricas probadas en orden (primero el maestro SVG).
_ICON_CANDIDATES = (
    _ICON_SVG,
    _PROJECT_ROOT / "assets" / "devhub-256.png",
    _PROJECT_ROOT / "assets" / "devhub.png",
)


def find_app_icon() -> QIcon:
    """Icono de la app: SVG maestro + PNGs generados (multitamaño).

    Un ``QIcon`` con varias pixmaps rinde nítido tanto en la bandeja
    (16-22px) como en diálogos (grandes). Fallback al tema si faltan
    los assets empaquetados.
    """
    icon = QIcon()
    if _ICON_SVG.is_file():
        icon.addFile(str(_ICON_SVG))
    for size in _ICON_PNG_SIZES:
        png = _PROJECT_ROOT / "assets" / f"devhub-{size}.png"
        if png.is_file():
            icon.addPixmap(QPixmap(str(png)))
    if not icon.isNull():
        return icon
    for candidate in _ICON_CANDIDATES:
        if candidate.is_file():
            candidate_icon = QIcon(str(candidate))
            if not candidate_icon.isNull():
                return candidate_icon
    return QIcon.fromTheme("utilities-terminal")


class DevHubTray:
    """Bandeja ligada a la ventana principal (sin herencia Qt)."""

    def __init__(self, window: Any, app: QApplication):
        self.window = window
        self.app = app
        self.tray = QSystemTrayIcon(find_app_icon(), app)
        self.tray.setToolTip("DevHub — Developer Hub")

        menu = QMenu()

        self.toggle_action = QAction("Mostrar DevHub", menu)
        self.toggle_action.triggered.connect(self.toggle_window)
        menu.addAction(self.toggle_action)

        self.autostart_action = QAction("Iniciar con el sistema", menu)
        self.autostart_action.setCheckable(True)
        self.autostart_action.setChecked(autostart.is_enabled())
        self.autostart_action.triggered.connect(self._on_autostart_toggled)
        menu.addAction(self.autostart_action)

        self.close_to_tray_action = QAction("Minimizar a la bandeja al cerrar", menu)
        self.close_to_tray_action.setCheckable(True)
        self.close_to_tray_action.setChecked(
            bool(window.config.get("close_to_tray", True))
        )
        self.close_to_tray_action.triggered.connect(self._on_close_to_tray_toggled)
        menu.addAction(self.close_to_tray_action)

        settings_action = QAction("Ajustes…", menu)
        settings_action.triggered.connect(self.show_settings)
        menu.addAction(settings_action)

        about_action = QAction("Acerca de DevHub", menu)
        about_action.triggered.connect(self.show_about)
        menu.addAction(about_action)

        check_action = QAction("Buscar actualizaciones…", menu)
        check_action.triggered.connect(self.check_updates)
        menu.addAction(check_action)

        menu.addSeparator()

        quit_action = QAction("Salir completamente", menu)
        quit_action.triggered.connect(self.quit_application)
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)
        set_tray_notifier(self.notify)

    def show(self) -> None:
        self.tray.show()
        self._sync_toggle_label()

    def hide(self) -> None:
        set_tray_notifier(None)
        self.tray.hide()

    def is_visible(self) -> bool:
        return self.tray.isVisible()

    # -- slots ---------------------------------------------------------
    def toggle_window(self) -> None:
        # H-2C-03: durante el drenaje no se reabre la ventana (show ya lo
        # impide); el ocultado normal sigue intacto fuera del drenaje.
        workers = getattr(self.window, "tmdb_workers", None)
        if (
            not self.window.isVisible()
            and workers is not None
            and workers.is_draining
        ):
            self._sync_toggle_label()
            return
        if self.window.isVisible():
            self.window.hide()
        else:
            self.window.show_from_external()
        self._sync_toggle_label()

    def quit_application(self) -> None:
        # Fase 2C (C3): salida diferida; el quit() definitivo llega cuando
        # el registro de trabajadores queda vacío. Ocultar el icono ya,
        # para no aceptar más interacciones durante el drenaje.
        try:
            self.window.request_quit()
        finally:
            try:
                self.hide()
            except RuntimeError:
                pass

    def show_settings(self) -> None:
        try:
            opener = getattr(self.window, "open_settings", None)
            if callable(opener):
                opener()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:show_settings fallo ignorado: %r", exc)

    def show_about(self) -> None:
        try:
            from ui.about import show_about
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:show_about fallo ignorado: %r", exc)
            return
        try:
            show_about(self.window, on_check_updates=self.check_updates)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:show_about fallo ignorado: %r", exc)

    def check_updates(self) -> None:
        try:
            self.window.check_updates_manual()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:check_updates fallo ignorado: %r", exc)

    def refresh_autostart(self) -> None:
        self.autostart_action.setChecked(autostart.is_enabled())

    def _restore_persisted_config(self, key: str, fallback: bool) -> bool:
        """M-1: realinea refs al valor persistido; retorna valor restaurado.

        Si la lectura del disco falla, se restaura el visual desde el
        valor disponible en memoria (sin afirmar persistencia) y el
        llamante muestra el aviso correspondiente.
        """
        restored = fallback
        try:
            from core.config import load_config as _load

            persisted = _load()
            if isinstance(persisted, dict):
                restored = bool(persisted.get(key, fallback))
                try:
                    self.window.config = persisted
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/tray.py:_restore_persisted_config fallo ignorado: %r", exc)
                for _tab in ("ocio_tab", "tasks_tab"):
                    try:
                        getattr(self.window, _tab).config = persisted
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/tray.py:_restore_persisted_config fallo ignorado: %r", exc)
            else:
                raise ValueError("configuración no válida")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:_restore_persisted_config fallo ignorado: %r", exc)
            # Fallo de lectura: no hay objeto persistido fiable; usar la
            # memoria vigente para no mostrar un estado inventado.
            try:
                mem = getattr(self.window, "config", None)
                if isinstance(mem, dict) and key in mem:
                    restored = bool(mem.get(key, fallback))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/tray.py:_restore_persisted_config fallo ignorado: %r", exc)
        try:
            self.close_to_tray_action.setChecked(restored)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:_restore_persisted_config fallo ignorado: %r", exc)
        return restored

    def _on_close_to_tray_toggled(self, checked: bool) -> None:
        try:
            from core.config import update_config

            fresh, _res = update_config(
                lambda c: c.__setitem__("close_to_tray", bool(checked))
            )
            self.window.config = fresh
            try:
                self.window.ocio_tab.config = fresh
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/tray.py:_on_close_to_tray_toggled fallo ignorado: %r", exc)
            try:
                self.window.tasks_tab.config = fresh
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/tray.py:_on_close_to_tray_toggled fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:_on_close_to_tray_toggled fallo ignorado: %r", exc)
            # M-1: no fingir guardado; restaurar visual + refs al valor
            # persistido y avisar de forma discreta.
            self._restore_persisted_config("close_to_tray", not checked)
            QMessageBox.warning(
                self.window,
                "Minimizar a la bandeja",
                "No se pudo guardar la preferencia. "
                "Se mantiene el último valor guardado.",
            )
        self._sync_toggle_label()

    def notify(self, title: str, body: str, urgency: str = "normal") -> bool:
        """Canal de notificaciones Windows (QSystemTrayIcon.showMessage)."""
        if not self.tray.isVisible():
            return False
        icon = (
            QSystemTrayIcon.MessageIcon.Critical
            if urgency == "critical"
            else QSystemTrayIcon.MessageIcon.Information
        )
        try:
            self.tray.showMessage(title, body, icon, 8000)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:notify fallo ignorado: %r", exc)
            return False
        return True

    # -- internos ------------------------------------------------------
    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_window()

    def _on_autostart_toggled(self, checked: bool) -> None:
        ok = autostart.set_enabled(checked)
        if not ok:
            self.autostart_action.setChecked(not checked)
            QMessageBox.warning(
                self.window,
                "Inicio automático",
                "No se pudo cambiar el inicio automático.\n"
                f"Método: {autostart.get_status()['method']}",
            )
            return
        # M-1: si el espejo en config falla, revertir el visual y avisar;
        # el estado del SO ya quedó aplicado y se resincroniza al arrancar.
        try:
            saved = bool(self.window.save_autostart_state(checked))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/tray.py:_on_autostart_toggled fallo ignorado: %r", exc)
            saved = False
        if not saved:
            self.autostart_action.setChecked(not checked)
            QMessageBox.warning(
                self.window,
                "Inicio automático",
                "El inicio automático se aplicó, pero no se pudo guardar "
                "la preferencia. Se mantiene el último valor guardado.",
            )
        self._sync_toggle_label()

    def _sync_toggle_label(self) -> None:
        self.toggle_action.setText(
            "Ocultar DevHub" if self.window.isVisible() else "Mostrar DevHub"
        )


def attach_tray(window: Any, app: QApplication) -> DevHubTray | None:
    """Crea y muestra la bandeja, o None si el sistema no ofrece bandeja."""
    try:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/tray.py:attach_tray fallo ignorado: %r", exc)
        return None
    try:
        tray = DevHubTray(window, app)
        tray.show()
        return tray
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/tray.py:attach_tray fallo ignorado: %r", exc)
        return None
