"""Portadas musicales: decodificación acotada + recorte cuadrado.

Único punto de render de carátulas para biblioteca, listas, cola,
mini-reproductor y Now Playing (antes cada superficie escalaba a su
manera: letterbox, expand sin recortar, sin DPR).

- ``cover_pixmap``: decodifica ya reducido al tamaño destino
  (``QImageReader.setScaledSize``), recorta centrado al cuadrado exacto
  y deja el ``devicePixelRatio`` lógico para HiDPI. Caché acotada con
  clave de ``core.image_pipeline.image_key`` (ruta + mtime + tamaño).
- ``rounded_cover_pixmap``: lo mismo con esquinas redondeadas por clip
  real (un ``border-radius`` QSS no recorta un ``QPixmap``).
- ``placeholder_pixmap``: degradado del tema + iniciales, para cuando
  no hay carátula (unifica los placeholders dispares).

Todo es defensivo: ante cualquier fallo devuelve ``None`` (o el
placeholder, donde aplica) y nunca lanza.
"""

from __future__ import annotations

import logging
import os
from collections import OrderedDict
from typing import Any

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QImageReader, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 192
_MAX_PLACEHOLDER_ENTRIES = 64
_cache: OrderedDict[str, QPixmap] = OrderedDict()
_placeholder_cache: OrderedDict[str, QPixmap] = OrderedDict()
_color_cache: OrderedDict[str, QColor | None] = OrderedDict()
_MAX_COLOR_ENTRIES = 128


def _cache_key(path: str, size: int, dpr: float) -> str | None:
    try:
        from core.image_pipeline import image_key, normalize_path

        norm = normalize_path(path)
        mtime_ns = os.stat(norm).st_mtime_ns
        target = max(1, int(round(size * dpr)))
        return image_key(norm, mtime_ns, target, target, float(dpr))
    except Exception as exc:  # noqa: BLE001 - sin caché si no se puede clavear
        logger.debug("ui/music_covers.py:_cache_key fallo ignorado: %r", exc)
        return None


def _decode_cover(path: str, target: int) -> QImage | None:
    """Decodifica reducido cubriendo ``target×target`` y recorta centrado."""
    try:
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        original = reader.size()
        if original.isValid() and original.width() > 0 and original.height() > 0:
            try:
                factor = max(
                    target / float(original.width()),
                    target / float(original.height()),
                )
                reader.setScaledSize(QSize(
                    max(1, int(round(original.width() * factor))),
                    max(1, int(round(original.height() * factor))),
                ))
            except Exception as exc:  # noqa: BLE001 - decodifica a tamaño completo
                logger.debug("ui/music_covers.py:_decode_cover scaledSize fallo ignorado: %r", exc)
        image = reader.read()
        if image.isNull():
            image = QImage(path)
        if image.isNull():
            return None
        scaled = image.scaled(
            target, target,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - target) // 2)
        y = max(0, (scaled.height() - target) // 2)
        cropped = scaled.copy(x, y, target, target)
        return None if cropped.isNull() else cropped
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin portada
        logger.debug("ui/music_covers.py:_decode_cover fallo ignorado: %r", exc)
        return None


def _round_pixmap(pixmap: QPixmap, radius_px: float, dpr: float) -> QPixmap:
    """Clip de esquinas redondeadas sobre copia transparente."""
    try:
        result = QPixmap(pixmap.size())
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        w = float(pixmap.width())
        h = float(pixmap.height())
        r = max(0.0, min(float(radius_px), w / 2.0, h / 2.0))
        path.addRoundedRect(QRectF(0, 0, w, h), r, r)
        painter.setClipPath(path)
        painter.drawPixmap(0, 0, pixmap)
        painter.end()
        if dpr and dpr > 0:
            result.setDevicePixelRatio(float(dpr))
        return result
    except Exception as exc:  # noqa: BLE001 - devuelve la copia sin clip
        logger.debug("ui/music_covers.py:_round_pixmap fallo ignorado: %r", exc)
        return pixmap


def cover_pixmap(path: Any, size: int, dpr: float = 1.0) -> QPixmap | None:
    """Carátula cuadrada ``size×size`` (lógica) recortada y cacheada."""
    try:
        text = str(path or "").strip()
        logical = max(1, int(size))
        ratio = float(dpr) if dpr and float(dpr) > 0 else 1.0
        if not text:
            return None
        key = _cache_key(text, logical, ratio)
        if key is not None:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
                return hit
        target = max(1, int(round(logical * ratio)))
        image = _decode_cover(text, target)
        if image is None:
            return None
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            return None
        if ratio != 1.0:
            pixmap.setDevicePixelRatio(ratio)
        if key is not None:
            _cache[key] = pixmap
            while len(_cache) > _MAX_ENTRIES:
                _cache.popitem(last=False)
        return pixmap
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin portada
        logger.debug("ui/music_covers.py:cover_pixmap fallo ignorado: %r", exc)
        return None


def rounded_cover_pixmap(
    path: Any, size: int, radius: int = 12, dpr: float = 1.0,
) -> QPixmap | None:
    """Como :func:`cover_pixmap` pero con esquinas redondeadas (clip real)."""
    try:
        ratio = float(dpr) if dpr and float(dpr) > 0 else 1.0
        pixmap = cover_pixmap(path, size, ratio)
        if pixmap is None:
            return None
        return _round_pixmap(pixmap, float(radius) * ratio, ratio)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin portada
        logger.debug("ui/music_covers.py:rounded_cover_pixmap fallo ignorado: %r", exc)
        return None


def _initials(title: str) -> str:
    try:
        letters: list[str] = []
        for word in str(title or "").replace("&", " ").split():
            for char in word:
                if char.isalpha():
                    letters.append(char.upper())
                    break
            if len(letters) >= 2:
                break
        return "".join(letters[:2]) or "♪"
    except Exception:  # noqa: BLE001 - el placeholder nunca rompe
        return "♪"


def placeholder_pixmap(title: Any, size: int, dpr: float = 1.0) -> QPixmap | None:
    """Placeholder único de música: fondo del tema + iniciales + ♪."""
    try:
        from ui.theme import SURFACE_ALT, TEXT, placeholder_font, placeholder_gradient

        logical = max(1, int(size))
        ratio = float(dpr) if dpr and float(dpr) > 0 else 1.0
        physical = max(1, int(round(logical * ratio)))
        text = str(title or "")
        key = f"{text}|{physical}|{ratio:.2f}"
        hit = _placeholder_cache.get(key)
        if hit is not None:
            _placeholder_cache.move_to_end(key)
            return hit
        pixmap = QPixmap(physical, physical)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        radius = min(12.0 * ratio, physical / 2.0)
        path.addRoundedRect(QRectF(0, 0, physical, physical), radius, radius)
        painter.setClipPath(path)
        painter.fillRect(QRectF(0, 0, physical, physical), QColor(SURFACE_ALT))
        try:
            import zlib

            peak = 26 + (zlib.crc32(text.encode("utf-8", "ignore")) % 26)
        except Exception:  # noqa: BLE001 - variación determinista si se puede
            peak = 38
        painter.fillRect(
            QRectF(0, 0, physical, physical),
            placeholder_gradient(physical, peak),
        )
        painter.setPen(QColor(TEXT))
        painter.setFont(placeholder_font(max(8, int(logical * 0.34 * ratio)), True))
        painter.drawText(
            QRectF(0, 0, physical, physical),
            Qt.AlignmentFlag.AlignCenter, _initials(text),
        )
        painter.setFont(placeholder_font(max(8, int(20 * ratio))))
        painter.drawText(
            QRectF(0, 0, physical, physical),
            Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter, "♪",
        )
        painter.end()
        if ratio != 1.0:
            pixmap.setDevicePixelRatio(ratio)
        _placeholder_cache[key] = pixmap
        while len(_placeholder_cache) > _MAX_PLACEHOLDER_ENTRIES:
            _placeholder_cache.popitem(last=False)
        return pixmap
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin placeholder
        logger.debug("ui/music_covers.py:placeholder_pixmap fallo ignorado: %r", exc)
        return None


def blank_pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    """Hueco transparente cuadrado (reserva el alto de fila sin icono)."""
    try:
        logical = max(1, int(size))
        ratio = float(dpr) if dpr and float(dpr) > 0 else 1.0
        physical = max(1, int(round(logical * ratio)))
        pixmap = QPixmap(physical, physical)
        pixmap.fill(Qt.GlobalColor.transparent)
        if ratio != 1.0:
            pixmap.setDevicePixelRatio(ratio)
        return pixmap
    except Exception:  # noqa: BLE001 - último recurso: 1×1
        return QPixmap(1, 1)


def device_dpr(widget: Any) -> float:
    """DPR del widget (1.0 si Qt no lo da). Boilerplate único."""
    try:
        return float(widget.devicePixelRatioF()) or 1.0
    except Exception:  # noqa: BLE001 - DPR por defecto
        return 1.0


def cover_label(
    title: Any, path: Any, size: int, radius: int = 12,
) -> QLabel:
    """``QLabel`` cuadrada con portada recortada o placeholder único."""
    label = QLabel()
    label.setFixedSize(size, size)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setAccessibleName(str(title or ""))
    try:
        from ui.theme import BORDER, SURFACE_ALT

        label.setStyleSheet(
            f"QLabel {{ background-color: {SURFACE_ALT};"
            f" border: 1px solid {BORDER}; border-radius: {radius}px; }}"
        )
    except Exception as exc:  # noqa: BLE001 - sin marco si el tema no carga
        logger.debug("ui/music_covers.py: fallo ignorado %r", exc)
    dpr = device_dpr(label)
    pixmap = rounded_cover_pixmap(path, size, radius, dpr)
    if pixmap is None:
        pixmap = placeholder_pixmap(title, size, dpr)
    if pixmap is not None and not pixmap.isNull():
        label.setPixmap(pixmap)
        label.setText("")
    else:
        label.setText("♪")
    return label


def dominant_color(path: Any) -> QColor | None:
    """Color dominante aproximado de la carátula (cacheado por ruta+mtime).

    Muestrea una miniatura de 32×32 con promedio ponderado por
    saturación (los grises pesan poco) y desatura un 25% hacia el gris
    medio para que el tinte ambiental sea sutil. ``None`` sin imagen.
    """
    try:
        text = str(path or "").strip()
        if not text:
            return None
        key = _cache_key(text, 32, 1.0)
        if key is not None and key in _color_cache:
            _color_cache.move_to_end(key)
            return _color_cache[key]
        reader = QImageReader(text)
        reader.setAutoTransform(True)
        try:
            reader.setScaledSize(QSize(32, 32))
        except Exception as exc:  # noqa: BLE001 - lee a tamaño completo si falla
            logger.debug("ui/music_covers.py:dominant_color scaledSize fallo ignorado: %r", exc)
        image = reader.read()
        if image.isNull():
            image = QImage(text)
        if image.isNull():
            result: QColor | None = None
        else:
            result = _average_color(image)
        if key is not None:
            _color_cache[key] = result
            while len(_color_cache) > _MAX_COLOR_ENTRIES:
                _color_cache.popitem(last=False)
        return result
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin tinte
        logger.debug("ui/music_covers.py:dominant_color fallo ignorado: %r", exc)
        return None


def _average_color(image: QImage) -> QColor | None:
    try:
        img = image.convertToFormat(QImage.Format.Format_RGB32)
        total_w = 0.0
        sum_r = sum_g = sum_b = 0.0
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                r, g, b = c.red(), c.green(), c.blue()
                hi = max(r, g, b)
                sat = hi - min(r, g, b)
                weight = 0.15 + sat / 255.0
                if hi < 32 or hi > 232:
                    weight *= 0.35
                total_w += weight
                sum_r += r * weight
                sum_g += g * weight
                sum_b += b * weight
        if total_w <= 0:
            return None
        r = int(round(sum_r / total_w))
        g = int(round(sum_g / total_w))
        b = int(round(sum_b / total_w))
        gray = (r + g + b) // 3
        r = int(round(r * 0.75 + gray * 0.25))
        g = int(round(g * 0.75 + gray * 0.25))
        b = int(round(b * 0.75 + gray * 0.25))
        return QColor(r, g, b)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin tinte
        logger.debug("ui/music_covers.py:_average_color fallo ignorado: %r", exc)
        return None


def cover_icon(path: Any, size: int, dpr: float = 1.0, *, blank: bool = False) -> QIcon | None:
    """``QIcon`` de lista/cola; con ``blank`` reserva hueco si no hay cover."""
    try:
        pixmap = cover_pixmap(path, size, dpr)
        if pixmap is None and blank:
            pixmap = blank_pixmap(size, dpr)
        return QIcon(pixmap) if pixmap is not None else None
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin icono
        logger.debug("ui/music_covers.py:cover_icon fallo ignorado: %r", exc)
        return None


def track_row_icon(widget: Any, track: Any, size: int = 32) -> QIcon | None:
    """Icono de fila (pista/álbum): hueco reservado si no hay cover.

    Único bloque para las listas de biblioteca/artista/cola
    (antes: import perezoso + DPR + ``blank`` copiados en cada
    superficie).
    """
    try:
        path = ""
        if isinstance(track, dict):
            path = str(track.get("cover") or track.get("poster") or "")
        return cover_icon(path, size, device_dpr(widget), blank=True)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: sin icono
        logger.debug("ui/music_covers.py:track_row_icon fallo ignorado: %r", exc)
        return None
