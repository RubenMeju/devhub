"""Desktop notifications (Linux ``notify-send`` / Windows tray).

Backend dual sin cambiar la firma pública: en Linux se conserva el
comportamiento histórico (``notify-send`` fire-and-forget). En Windows se
delega en el notificador de la bandeja (``QSystemTrayIcon.showMessage``,
registrado por ``ui/tray.py`` vía :func:`set_tray_notifier`); sin bandeja
disponible se retorna ``False`` de forma documentada y los llamadores ya
toleran ese caso.

The calls are fire-and-forget so the Qt event loop is never blocked.
Every failure is reported as ``False`` and callers can decide later.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

_logger = logging.getLogger(__name__)

from core.platform_utils import _os_name
from core.task_manager import (
    STATUS_CANCELLED,
    STATUS_ERROR,
    STATUS_SUCCESS,
    format_duration,
)

_TrayNotifier = Callable[[str, str, str], bool]
_tray_notifier: _TrayNotifier | None = None


def set_tray_notifier(notifier: _TrayNotifier | None) -> None:
    """Registra el notificador de la bandeja (ui/tray). Solo Windows lo usa."""
    global _tray_notifier
    _tray_notifier = notifier


def get_tray_notifier() -> _TrayNotifier | None:
    """Notificador registrado (o None). Útil en tests."""
    return _tray_notifier

APP_NAME = "devhub"
DEFAULT_ICON = "utilities-terminal"
DEFAULT_EXPIRE_MS = 8000
_MAX_BODY = 320
_MAX_TITLE = 120


def is_available(command: str = "notify-send") -> bool:
    """Return whether the notification helper exists on this system."""
    return shutil.which(command) is not None


def _shorten(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _config_notification_prefs() -> tuple[bool, int]:
    """Lee ``notifications`` de la configuración (fallback seguro)."""
    try:
        from core.config import sanitize_notifications_settings, load_config

        enabled, expire_ms = sanitize_notifications_settings(
            load_config().get("notifications")
        )
        return bool(enabled), int(expire_ms)
    except Exception as exc:  # noqa: BLE001 - fallback seguro documentado
        _logger.debug("prefs de notificación ilegibles (%s)", type(exc).__name__)
        return True, DEFAULT_EXPIRE_MS


def headset_low_notifications_enabled() -> bool:
    """Interruptor propio del aviso de batería baja de auriculares.

    Independiente del toggle global: el llamante (Dashboard) lo
    consulta además de pasar por :func:`send`. Fallback seguro: ``True``.
    """
    try:
        from core.config import load_config, sanitize_headset_low_setting

        return bool(sanitize_headset_low_setting(load_config().get("notifications")))
    except Exception as exc:  # noqa: BLE001 - fallback seguro documentado
        _logger.debug("preferencia de auriculares ilegible (%s)", type(exc).__name__)
        return True


def send(
    title: str,
    body: str = "",
    *,
    urgency: str = "normal",
    icon: str = DEFAULT_ICON,
    expire_ms: int | None = None,
    app_name: str = APP_NAME,
) -> bool:
    """Send a desktop notification, returning ``True`` if it was launched.

    Respeta la sección ``notifications`` de la configuración: si están
    desactivadas no se envía nada, y ``expire_ms`` omitido usa la
    duración configurada (con fallback seguro). Nunca lanza.
    """
    try:
        enabled, configured_expire = _config_notification_prefs()
        if not enabled:
            return False
        if expire_ms is None:
            expire_ms = configured_expire
    except Exception as exc:  # noqa: BLE001 - nunca lanzar (docstring)
        _logger.debug("no se pudieron leer prefs (%s)", type(exc).__name__)
        if expire_ms is None:
            expire_ms = DEFAULT_EXPIRE_MS
    if _os_name() == "nt":
        # Windows: delegar en la bandeja; sin ella no hay canal nativo.
        notifier = _tray_notifier
        if notifier is None:
            return False
        try:
            return bool(
                notifier(
                    _shorten(title, _MAX_TITLE) or APP_NAME,
                    _shorten(body, _MAX_BODY),
                    urgency if urgency in {"low", "normal", "critical"} else "normal",
                )
            )
        except Exception as exc:  # noqa: BLE001 - notifier ajeno (bandeja): degradar a False
            _logger.debug("notificador de bandeja falló: %s", type(exc).__name__)
            return False

    executable = shutil.which("notify-send")
    if executable is None:
        return False

    try:
        duration = max(1000, int(expire_ms))
    except (TypeError, ValueError):
        duration = DEFAULT_EXPIRE_MS

    arguments = [
        executable,
        "--app-name",
        str(app_name),
        "--icon",
        str(icon),
        "--urgency",
        urgency if urgency in {"low", "normal", "critical"} else "normal",
        "--expire-time",
        str(duration),
        _shorten(title, _MAX_TITLE) or APP_NAME,
        _shorten(body, _MAX_BODY),
    ]

    try:
        if _os_name() == "nt":  # defensa: send() ya derivó arriba
            return False
        subprocess.Popen(  # noqa: S603 - argv fijo notify-send, sin shell
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except (OSError, ValueError):
        return False
    return True


def _notification_text(task: dict[str, Any]) -> tuple[str, str, str]:
    status = task.get("status")
    project = str(task.get("project") or APP_NAME)
    command = str(task.get("command") or "")
    message = str(task.get("message") or "")

    if status == STATUS_SUCCESS:
        title = f"{project} · tarea completada"
        urgency = "normal"
    elif status == STATUS_ERROR:
        title = f"{project} · tarea con error"
        urgency = "critical"
    elif status == STATUS_CANCELLED:
        title = f"{project} · tarea cancelada"
        urgency = "low"
    else:
        title = f"{project} · aviso"
        urgency = "normal"

    details: list[str] = []
    if command:
        details.append(_shorten(command, 170))
    duration = format_duration(task.get("started_at"), task.get("finished_at"))
    if duration and status in {STATUS_SUCCESS, STATUS_ERROR, STATUS_CANCELLED}:
        details.append(duration)
    exit_code = task.get("exit_code")
    if status == STATUS_ERROR and exit_code is not None:
        details.append(f"código {exit_code}")
    if message and message != command:
        details.append(_shorten(message, 170))

    return title, " · ".join(details), urgency


def notify_task_finished(
    task: dict[str, Any],
    *,
    expire_ms: int | None = None,
) -> bool:
    """Send the standard notification for a completed task record."""
    title, body, urgency = _notification_text(task)
    return send(
        title,
        body or "Sin detalles adicionales",
        urgency=urgency,
        expire_ms=expire_ms,
    )
