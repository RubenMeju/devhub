"""Desktop notifications through ``notify-send``.

The calls are fire-and-forget so the Qt event loop is never blocked by a
slow DBus session.  Every failure is reported as ``False`` and callers can
decide whether to retry later.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import Any

from core.task_manager import (
    STATUS_CANCELLED,
    STATUS_ERROR,
    STATUS_SUCCESS,
    format_duration,
)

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


def send(
    title: str,
    body: str = "",
    *,
    urgency: str = "normal",
    icon: str = DEFAULT_ICON,
    expire_ms: int = DEFAULT_EXPIRE_MS,
    app_name: str = APP_NAME,
) -> bool:
    """Send a desktop notification, returning ``True`` if it was launched."""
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
        subprocess.Popen(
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
    expire_ms: int = DEFAULT_EXPIRE_MS,
) -> bool:
    """Send the standard notification for a completed task record."""
    title, body, urgency = _notification_text(task)
    return send(
        title,
        body or "Sin detalles adicionales",
        urgency=urgency,
        expire_ms=expire_ms,
    )
