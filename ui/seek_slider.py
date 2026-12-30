"""Slider de progreso con clic-para-saltar y burbuja de tiempo (Fase 1).

``ClickSeekSlider`` es un ``QSlider`` estándar con la misma API, rangos
(``setRange``/``SingleStep``/``PageStep``) y señales (``sliderMoved``,
``valueChanged``, ``sliderPressed``/``sliderReleased``) que el original:

- Clic izquierdo en cualquier punto salta a esa posición emitiendo
  ``valueChanged`` (vía ``setValue``) + ``sliderMoved``, exactamente las
  mismas señales que un arrastre: el flujo ``seek``/guardado existente
  no cambia.
- Arrastrar desde el clic sigue buscando en absoluto (con ``sliderDown``
  activo para que ``isSliderDown``/``is_interacting`` lo respeten).
- Burbuja con el tiempo bajo el cursor (pintada en ``paintEvent``,
  sin ventanas nuevas: válida también sobre el vídeo nativo en X11).
- Tirador visible solo en hover o arrastre (propiedad dinámica
  ``hovering`` que el QSS de ``theme.player_slider_qss`` usa).

Sin dependencias nuevas; compatible con ``HAS_MULTIMEDIA=False``.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSlider, QStyle

from ui.player_time import format_time_ms


logger = logging.getLogger(__name__)
def _format_time_ms(value_ms: int) -> str:
    return str(format_time_ms(value_ms))


class ClickSeekSlider(QSlider):
    """QSlider horizontal con seek absoluto por clic y burbuja de tiempo."""

    BUBBLE_W = 52
    BUBBLE_H = 22

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent=None) -> None:
        super().__init__(orientation, parent)
        self._hover_x: int | None = None
        self._bubble_text: str | None = None
        self._chapters: list[tuple[int, str]] = []
        self.setMouseTracking(True)
        try:
            self.valueChanged.connect(self._sync_accessible_text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:__init__ valueChanged fallo ignorado: %r", exc)
        try:
            self.setProperty("hovering", False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:__init__ fallo ignorado: %r", exc)

    def _sync_accessible_text(self, value: int | None = None) -> None:
        """Valor accesible «m:ss de m:ss» (también al saltar por clic)."""
        try:
            current = int(self.value() if value is None else value)
            total = int(self.maximum())
            if total > 0:
                text = f"{_format_time_ms(current)} de {_format_time_ms(total)}"
            else:
                text = _format_time_ms(current)
            # Sin setAccessibleValueText en QWidget: valor en el nombre.
            self.setAccessibleName(f"Posición de reproducción: {text}")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:_sync_accessible_text fallo ignorado: %r", exc)

    # -- geometría ----------------------------------------------------
    def _value_for_x(self, x: float) -> int:
        """Valor correspondiente a la coordenada x (solo horizontal)."""
        try:
            width = max(1, int(self.width()))
            pos = max(0, min(width, int(x)))
            return int(
                QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(), pos, width
                )
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:_value_for_x fallo ignorado: %r", exc)
            return int(self.value())

    def _refresh_hover(self, on: bool) -> None:
        try:
            if bool(self.property("hovering")) != bool(on):
                self.setProperty("hovering", bool(on))
                try:
                    self.style().polish(self)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/seek_slider.py:_refresh_hover fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:_refresh_hover fallo ignorado: %r", exc)

    def _seek_to_x(self, x: float) -> None:
        """Salta al valor bajo x con las mismas señales que un arrastre.

        Qt ya emite ``sliderMoved`` desde ``setValue`` cuando el slider
        está presionado: solo se emite a mano si no lo hizo (una única
        emisión por salto, como un arrastre normal).
        """
        if self.orientation() != Qt.Orientation.Horizontal:
            return
        if int(self.maximum()) <= int(self.minimum()):
            return
        value = int(self._value_for_x(x))
        try:
            down = bool(self.isSliderDown())
            changed = int(value) != int(self.value())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:_seek_to_x fallo ignorado: %r", exc)
            down, changed = False, True
        try:
            self.setValue(value)  # emite valueChanged (y sliderMoved si down)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:_seek_to_x fallo ignorado: %r", exc)
        if not down and changed:
            try:
                self.sliderMoved.emit(int(value))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/seek_slider.py:_seek_to_x fallo ignorado: %r", exc)

    def _update_bubble(self, x: float | None) -> None:
        if x is None:
            self._hover_x = None
            self._bubble_text = None
            return
        self._hover_x = int(x)
        try:
            self._bubble_text = _format_time_ms(self._value_for_x(x))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:_update_bubble fallo ignorado: %r", exc)
            self._bubble_text = None

    def set_chapters(self, chapters) -> None:
        """Fija las marcas de capítulo ``(inicio_ms, título)``. Nunca lanza."""
        try:
            marks: list[tuple[int, str]] = []
            for item in chapters or []:
                try:
                    marks.append((int(item[0]), str(item[1])))
                except Exception as exc:  # noqa: BLE001 - marca ilegible: se salta
                    logger.debug("ui/seek_slider.py:set_chapters marca ignorada: %r", exc)
                    continue
            marks.sort(key=lambda m: m[0])
            self._chapters = marks
            self.update()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin marcas
            logger.debug("ui/seek_slider.py:set_chapters fallo ignorado: %r", exc)

    def _paint_chapter_marks(self, painter) -> None:  # type: ignore[no-untyped-def]
        """Dibuja una raya por capítulo sobre la pista del seek."""
        try:
            if not self._chapters or int(self.maximum()) <= int(self.minimum()):
                return
            lo, hi = int(self.minimum()), int(self.maximum())
            travel = max(0, int(self.width()) - 14)
            cy = int(self.height()) // 2
            painter.save()
            try:
                painter.setPen(QPen(QColor(255, 255, 255, 170), 2))
                for start_ms, _title in self._chapters:
                    if start_ms <= lo or start_ms >= hi:
                        continue
                    ratio = (start_ms - lo) / (hi - lo)
                    x = 7 + int(ratio * travel)
                    painter.drawLine(x, cy - 5, x, cy + 5)
            finally:
                painter.restore()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin marcas
            logger.debug("ui/seek_slider.py:_paint_chapter_marks fallo ignorado: %r", exc)

    # -- eventos ------------------------------------------------------
    def mousePressEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            if (
                event.button() == Qt.MouseButton.LeftButton
                and self.orientation() == Qt.Orientation.Horizontal
                and int(self.maximum()) > int(self.minimum())
            ):
                try:
                    pos = event.position()
                    x = float(pos.x())
                except AttributeError:
                    x = float(event.x())
                # Primero down=True: así setValue emite sliderMoved con
                # isSliderDown()==True (origen "slider", con throttle) en
                # vez de un sliderMoved manual clasificado como "release"
                # que bypassaba el throttle y duplicaba el setPosition.
                self.setSliderDown(True)
                self._seek_to_x(x)
                self._update_bubble(x)
                self._refresh_hover(True)
                self.update()
                event.accept()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:mousePressEvent fallo ignorado: %r", exc)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            if self.orientation() == Qt.Orientation.Horizontal:
                try:
                    pos = event.position()
                    x = float(pos.x())
                except AttributeError:
                    x = float(event.x())
                if bool(self.isSliderDown()):
                    self._seek_to_x(x)
                self._update_bubble(x)
                self.update()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:mouseMoveEvent fallo ignorado: %r", exc)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        try:
            if bool(self.isSliderDown()):
                self.setSliderDown(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:mouseReleaseEvent fallo ignorado: %r", exc)
        try:
            self._refresh_hover(bool(self.underMouse()))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:mouseReleaseEvent fallo ignorado: %r", exc)
        self.update()
        super().mouseReleaseEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        self._refresh_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        self._update_bubble(None)
        self._refresh_hover(False)
        self.update()
        super().leaveEvent(event)

    # -- burbuja ------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802 (firma Qt)
        super().paintEvent(event)
        if self._hover_x is None or self._bubble_text is None:
            # Sin burbuja: las marcas se pintan con el propio painter del
            # bloque inferior creando uno efímero.
            try:
                marks_painter = QPainter(self)
                try:
                    self._paint_chapter_marks(marks_painter)
                finally:
                    marks_painter.end()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin marcas
                logger.debug("ui/seek_slider.py:paintEvent marcas fallo ignorado: %r", exc)
            return
        try:
            if int(self.maximum()) <= int(self.minimum()):
                return
            painter = QPainter(self)
            try:
                self._paint_chapter_marks(painter)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                w = min(int(self.BUBBLE_W), max(30, int(self.width()) // 4))
                h = int(self.BUBBLE_H)
                x = max(0, min(int(self.width()) - w, int(self._hover_x) - w // 2))
                y = 0
                painter.setPen(QPen(QColor(255, 255, 255, 45)))
                painter.setBrush(QColor(10, 10, 14, 225))
                painter.drawRoundedRect(x, y, w, h, 7, 7)
                painter.setPen(QColor(255, 255, 255))
                metrics = QFontMetrics(painter.font())
                text = str(self._bubble_text)
                elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, w - 8)
                painter.drawText(x, y, w, h, Qt.AlignmentFlag.AlignCenter, elided)
            finally:
                painter.end()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/seek_slider.py:paintEvent fallo ignorado: %r", exc)
