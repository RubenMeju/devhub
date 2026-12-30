"""Capítulos de un archivo vía ffprobe (opcional), sin Qt.

``ffprobe -show_chapters -of json``: si ffprobe no está, falla o el
archivo no tiene capítulos, se devuelve lista vacía (nunca se inventan
marcas). El runner es inyectable para tests, como en
:mod:`core.stream_gain`. Nunca lanza.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger(__name__)

RunFn = Callable[..., Any]


@dataclass(frozen=True)
class Chapter:
    start_ms: int
    end_ms: int
    title: str


def _default_runner(cmd: list[str]) -> Any:
    try:
        env = dict(os.environ)
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        return subprocess.run(  # noqa: S603 - argv ffprobe construido aqui, sin shell
            cmd, capture_output=True, text=True, timeout=5, check=False, env=env
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _safe_input_path(path: str) -> str:
    """Ruta absoluta normalizada para que nunca se lea como opción."""
    try:
        text = str(path or "")
        if not text:
            return ""
        from pathlib import Path

        resolved = str(Path(text).expanduser().resolve())
        if resolved and not resolved.startswith("-"):
            return resolved
        return "file:" + resolved
    except (OSError, RuntimeError, TypeError, ValueError):
        try:
            text = str(path or "")
        except Exception:  # noqa: BLE001 - __str__ hostil: contrato nunca lanza
            return ""
        return "file:" + text if text.startswith("-") else text


def ffprobe_chapters_command(ffprobe: str, path: str) -> list[str]:
    return [
        str(ffprobe),
        "-v",
        "error",
        "-show_chapters",
        "-of",
        "json",
        _safe_input_path(path),
    ]


def parse_ffprobe_chapters(text: str) -> list[Chapter]:
    """Parsea la salida JSON de ``ffprobe -show_chapters``. Nunca lanza."""
    try:
        data = json.loads(text or "")
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    raw = data.get("chapters") if isinstance(data, dict) else None
    chapters: list[Chapter] = []
    for index, entry in enumerate(raw or []):
        try:
            start = int(round(float(entry.get("start_time")) * 1000))
            end = int(round(float(entry.get("end_time")) * 1000))
        except (AttributeError, TypeError, ValueError, OverflowError) as exc:
            logger.debug("core/media_chapters.py:parse_ffprobe_chapters capítulo ignorado: %r", exc)
            continue
        if end < start:
            end = start
        title = ""
        try:
            tags = entry.get("tags") or {}
            if isinstance(tags, dict):
                title = str(tags.get("title") or "").strip()
        except (AttributeError, TypeError, ValueError):
            title = ""
        if not title:
            title = f"Capítulo {index + 1}"
        chapters.append(Chapter(start_ms=start, end_ms=end, title=title))
    chapters.sort(key=lambda c: c.start_ms)
    return chapters


def load_media_chapters(
    path: object,
    *,
    runner: RunFn | None = None,
    which: Callable[[str], Any] = shutil.which,
) -> list[Chapter]:
    """Carga los capítulos de ``path`` con ffprobe. Nunca lanza."""
    try:
        target = str(path or "")
    except Exception:  # noqa: BLE001 - ruta ilegible = sin capítulos
        return []
    if not target:
        return []
    try:
        ffprobe = which("ffprobe")
    except Exception:  # noqa: BLE001 - which falló = sin capítulos
        return []
    if not ffprobe:
        return []
    run = runner or _default_runner
    try:
        res = run(ffprobe_chapters_command(str(ffprobe), target))
    except Exception as exc:  # noqa: BLE001 - ffprobe falló = sin capítulos
        logger.debug("core/media_chapters.py:load_media_chapters fallo ignorado: %r", exc)
        return []
    if res is None or getattr(res, "returncode", 1) != 0:
        return []
    return parse_ffprobe_chapters(str(getattr(res, "stdout", "") or ""))


__all__ = [
    "Chapter",
    "ffprobe_chapters_command",
    "load_media_chapters",
    "parse_ffprobe_chapters",
]
