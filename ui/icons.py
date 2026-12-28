"""Iconos SVG monocromos del reproductor (Fase 1 rediseño visual).

Los SVG viven en ``assets/icons/player/*.svg`` (trazo/relleno monocromo,
dibujados para DevHub con estilo inspirado en Lucide, licencia ISC).
Este módulo los carga, los tiñe con el color pedido y devuelve un
``QIcon`` con estados normal/disabled y caché.

Si ``QtSvg`` no está disponible o falta el archivo, las funciones
devuelven ``None``/``False`` y el llamante debe usar un texto simple
(sin emojis) como fallback en vez de romper.
"""

from __future__ import annotations

import logging

from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QPushButton

from ui.theme import TEXT_FAINT

try:  # QtSvg viene con PySide6_Essentials; opcional por robustez.
    from PySide6.QtSvg import QSvgRenderer

    _HAS_QTSVG = True
except ImportError:  # pragma: no cover - depende del entorno
    QSvgRenderer = None  # type: ignore[assignment,misc]
    _HAS_QTSVG = False

logger = logging.getLogger(__name__)
ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons" / "player"
SETTINGS_ICON_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "icons" / "settings"
)
VAULT_ICON_DIR = (
    Path(__file__).resolve().parent.parent / "assets" / "icons" / "vault"
)

DEFAULT_COLOR = "#ffffff"
DEFAULT_DISABLED_COLOR = TEXT_FAINT

_icon_cache: dict[tuple[str, str, str, int], QIcon] = {}


def has_svg_support() -> bool:
    """True si se pueden renderizar los SVG en este entorno."""
    return bool(_HAS_QTSVG)


def icon_path(name: str) -> Path:
    """Ruta del SVG ``name`` (sin extensión)."""
    return ICON_DIR / f"{name}.svg"


def _tinted_pixmap(renderer: QSvgRenderer, color: str, size_px: int) -> QPixmap | None:
    """Renderiza y tiñe de forma opaca preservando el alfa original."""
    try:
        side = max(8, int(size_px))
        base = QPixmap(side, side)
        base.fill(QColor(0, 0, 0, 0))
        painter = QPainter(base)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        if base.isNull():
            return None
        # Tiñe: conserva el alfa del trazo/relleno, impone el color.
        tinted = QPixmap(side, side)
        tinted.fill(QColor(0, 0, 0, 0))
        painter = QPainter(tinted)
        try:
            painter.drawPixmap(0, 0, base)
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(tinted.rect(), QColor(color))
        finally:
            painter.end()
        return tinted
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/icons.py:_tinted_pixmap fallo ignorado: %r", exc)
        return None


def _render_icon(
    path: Path,
    key: tuple[str, str, str, int],
    *,
    color: str,
    disabled_color: str,
    size_px: int,
) -> QIcon | None:
    if not _HAS_QTSVG or QSvgRenderer is None:
        return None
    cached = _icon_cache.get(key)
    if cached is not None:
        return cached
    try:
        if not path.is_file():
            return None
        renderer = QSvgRenderer(str(path))
        if not renderer.isValid():
            return None
        icon = QIcon()
        normal = _tinted_pixmap(renderer, color, size_px)
        if normal is None or normal.isNull():
            return None
        icon.addPixmap(normal, QIcon.Mode.Normal, QIcon.State.Off)
        try:
            disabled = _tinted_pixmap(renderer, disabled_color, size_px)
            if disabled is not None and not disabled.isNull():
                icon.addPixmap(disabled, QIcon.Mode.Disabled, QIcon.State.Off)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/icons.py:<módulo> fallo ignorado: %r", exc)
        _icon_cache[key] = icon
        return icon
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/icons.py:<módulo> fallo ignorado: %r", exc)
        return None


def player_icon(
    name: str,
    *,
    color: str = DEFAULT_COLOR,
    disabled_color: str = DEFAULT_DISABLED_COLOR,
    size_px: int = 26,
) -> QIcon | None:
    """QIcon teñido para ``name`` o ``None`` si no se puede renderizar.

    Sin emojis ni dependencias extra: solo QtSvg + QPainter.
    """
    return _render_icon(
        icon_path(name),
        (str(name), str(color), str(disabled_color), int(size_px)),
        color=color,
        disabled_color=disabled_color,
        size_px=int(size_px),
    )


def settings_icon(
    name: str,
    *,
    color: str = DEFAULT_COLOR,
    disabled_color: str = DEFAULT_DISABLED_COLOR,
    size_px: int = 18,
) -> QIcon | None:
    """QIcon teñido para las secciones de Ajustes (``assets/icons/settings``)."""
    return _render_icon(
        SETTINGS_ICON_DIR / f"{name}.svg",
        (f"settings/{name}", str(color), str(disabled_color), int(size_px)),
        color=color,
        disabled_color=disabled_color,
        size_px=int(size_px),
    )


def vault_icon(
    name: str,
    *,
    color: str = DEFAULT_COLOR,
    disabled_color: str = DEFAULT_DISABLED_COLOR,
    size_px: int = 18,
) -> QIcon | None:
    """QIcon teñido para la Bóveda (``assets/icons/vault``)."""
    return _render_icon(
        VAULT_ICON_DIR / f"{name}.svg",
        (f"vault/{name}", str(color), str(disabled_color), int(size_px)),
        color=color,
        disabled_color=disabled_color,
        size_px=int(size_px),
    )


def set_vault_button_icon(
    button: QPushButton,
    name: str,
    *,
    color: str = DEFAULT_COLOR,
    disabled_color: str = DEFAULT_DISABLED_COLOR,
    size_px: int = 18,
) -> bool:
    """Aplica un icono de la Bóveda al botón; True si se aplicó."""
    try:
        icon = vault_icon(
            name, color=color, disabled_color=disabled_color, size_px=size_px
        )
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/icons.py:<módulo> fallo ignorado: %r", exc)
        icon = None
    if icon is None or icon.isNull():
        return False
    try:
        button.setIcon(icon)
        from PySide6.QtCore import QSize

        button.setIconSize(QSize(int(size_px), int(size_px)))
        return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/icons.py:<módulo> fallo ignorado: %r", exc)
        return False


def set_button_icon(
    button: QPushButton,
    name: str,
    *,
    color: str = DEFAULT_COLOR,
    disabled_color: str = DEFAULT_DISABLED_COLOR,
    size_px: int = 26,
) -> bool:
    """Aplica el icono SVG al botón; True si se aplicó, False si fallback."""
    try:
        icon = player_icon(name, color=color, disabled_color=disabled_color, size_px=size_px)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/icons.py:<módulo> fallo ignorado: %r", exc)
        icon = None
    if icon is None or icon.isNull():
        return False
    try:
        button.setIcon(icon)
        from PySide6.QtCore import QSize

        button.setIconSize(QSize(int(size_px), int(size_px)))
        return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("ui/icons.py:<módulo> fallo ignorado: %r", exc)
        return False


def clear_icon_cache() -> None:
    """Vacía la caché (solo tests)."""
    _icon_cache.clear()


def set_play_pause_icon(
    btn: QPushButton,
    playing: bool,
    *,
    size_px: int = 24,
    text_playing: str = "Pausar",
    text_paused: str = "Reproducir",
    tooltip_playing: str | None = None,
    tooltip_paused: str | None = None,
) -> None:
    """Icono play/pausa en ``btn`` (fallback de texto si no hay SVG).

    Único para mini/transporte/overlay/player (antes el mismo
    cuerpo copiado en 4 superficies con textos divergentes).
    """
    try:
        name = "pause" if playing else "play"
        if not set_button_icon(btn, name, size_px=size_px):
            btn.setText(text_playing if playing else text_paused)
        else:
            btn.setText("")
        if tooltip_playing is not None or tooltip_paused is not None:
            btn.setToolTip(tooltip_playing if playing else tooltip_paused)
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("ui/icons.py:set_play_pause_icon fallo ignorado: %r", exc)


def set_mute_icon(
    btn: QPushButton,
    muted: bool,
    *,
    size_px: int = 20,
    text_muted: str = "Silencio",
    text_unmuted: str = "Sonido",
    tooltip_muted: str | None = None,
    tooltip_unmuted: str | None = None,
    accessible_muted: str | None = None,
    accessible_unmuted: str | None = None,
) -> None:
    """Icono de mute en ``btn`` (fallback de texto si no hay SVG)."""
    try:
        name = "volume_muted" if muted else "volume"
        if not set_button_icon(btn, name, size_px=size_px):
            btn.setText(text_muted if muted else text_unmuted)
        else:
            btn.setText("")
        if tooltip_muted is not None or tooltip_unmuted is not None:
            btn.setToolTip(tooltip_muted if muted else tooltip_unmuted)
        if accessible_muted is not None or accessible_unmuted is not None:
            btn.setAccessibleName(accessible_muted if muted else accessible_unmuted)
    except Exception as exc:  # noqa: BLE001 - nunca lanza
        logger.debug("ui/icons.py:set_mute_icon fallo ignorado: %r", exc)
