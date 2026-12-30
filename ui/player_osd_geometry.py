"""Geometría pura de las OSD del reproductor (sin ventanas reales).

Funciones de tuplas ``(x, y, ancho, alto)`` para colocar la barra
inferior, el título, el flash y la tarjeta «siguiente», y para recolocar
geometrías guardadas (PiP) cuando caen fuera de las pantallas actuales.
Testeables sin QApplication ni compositor.
"""

from __future__ import annotations

#: Rectángulo como (x, y, ancho, alto) en coordenadas globales.
Rect = tuple[int, int, int, int]


def _ints(rect: Rect) -> Rect:
    return (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))


def bottom_bar_rect(win: Rect, height: int, min_width: int = 320) -> Rect:
    """Barra inferior a ancho completo de ``win`` con alto ``height``."""
    x, y, w, h = _ints(win)
    width = max(int(min_width), w)
    bar_h = max(0, int(height))
    return (x, y + max(0, h - bar_h), width, bar_h)


def top_bar_rect(win: Rect, height: int, margin_top: int, min_width: int = 320) -> Rect:
    """Barra superior a ancho completo, separada ``margin_top`` del borde."""
    x, y, w, _h = _ints(win)
    return (x, y + int(margin_top), max(int(min_width), w), max(0, int(height)))


def centered_rect(win: Rect, size: int, min_width: int = 320, min_height: int = 200) -> Rect:
    """Cuadrado de ``size`` centrado en ``win`` (flash central)."""
    x, y, w, h = _ints(win)
    side = int(size)
    cx = x + (max(int(min_width), w) - side) // 2
    cy = y + (max(int(min_height), h) - side) // 2
    return (cx, cy, side, side)


def card_rect(
    win: Rect,
    card_width: int,
    card_height: int,
    *,
    overlay_height: int,
    margin: int,
    min_width: int = 320,
    min_height: int = 200,
    min_card_width: int = 280,
) -> Rect:
    """Tarjeta abajo a la derecha, sobre la barra inferior."""
    x, y, w, h = _ints(win)
    width = max(int(min_width), w)
    height = max(int(min_height), h)
    cw = min(int(card_width), max(int(min_card_width), width - 2 * int(margin)))
    ch = int(card_height)
    rx = x + width - cw - int(margin)
    ry = y + max(0, height - int(overlay_height) - ch - int(margin))
    return (rx, ry, cw, ch)


def rect_visible_on_screen(rect: Rect, screen: Rect, min_visible_px: int = 50) -> bool:
    """True si ``rect`` solapa ``screen`` al menos ``min_visible_px``."""
    x, y, w, h = _ints(rect)
    sx, sy, sw, sh = _ints(screen)
    overlap_w = min(x + w, sx + sw) - max(x, sx)
    overlap_h = min(y + h, sy + sh) - max(y, sy)
    need = max(1, int(min_visible_px))
    return overlap_w >= need and overlap_h >= need


def clamp_rect_to_screens(rect: Rect, screens: list[Rect], min_visible_px: int = 50) -> Rect:
    """Recoloca ``rect`` si no es visible en ninguna pantalla.

    Si solapa alguna pantalla lo suficiente, se devuelve tal cual. Si no,
    se mete entero en la primera pantalla (clamp por eje; si es más
    grande que la pantalla, se ancla a su esquina superior izquierda).
    Sin pantallas: el rectángulo original. Nunca lanza.
    """
    try:
        x, y, w, h = _ints(rect)
        candidates = [_ints(s) for s in (screens or [])]
    except Exception:  # noqa: BLE001 - rect ilegible: sin recolocar
        return rect
    if not candidates:
        return (x, y, w, h)
    for screen in candidates:
        if rect_visible_on_screen((x, y, w, h), screen, min_visible_px):
            return (x, y, w, h)
    sx, sy, sw, sh = candidates[0]
    nx = min(max(x, sx), max(sx, sx + sw - w)) if sw >= w else sx
    ny = min(max(y, sy), max(sy, sy + sh - h)) if sh >= h else sy
    return (nx, ny, w, h)


__all__ = [
    "Rect",
    "bottom_bar_rect",
    "card_rect",
    "centered_rect",
    "clamp_rect_to_screens",
    "rect_visible_on_screen",
    "top_bar_rect",
]
