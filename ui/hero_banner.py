"""Portada dinámica del Home de Ocio (Fase 1).

Hero panorámico con imagen provisional recortada del póster existente:
el banner acepta ``set_artwork(poster_path, backdrop_path=None)`` y
cuando existan backdrops reales los preferirá sin cambiar de firma.
Degradado inferior para legibilidad del texto superpuesto.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import (
    HERO_HEIGHT,
    OCIO_BG,
    OCIO_HOME_QSS,
    TEXT,
    TEXT_MUTED,
    placeholder_font,
    placeholder_gradient,
)


class HeroBanner(QFrame):
    """Portada con imagen, metadatos, sinopsis y acciones."""

    play_requested = Signal(dict)
    info_requested = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("heroBanner")
        self.setStyleSheet(OCIO_HOME_QSS)
        self.setMinimumHeight(HERO_HEIGHT)
        self.setMaximumHeight(HERO_HEIGHT + 60)
        self._item: dict[str, Any] | None = None
        self._artwork: QPixmap | None = None
        self._poster_path: str | None = None
        self._backdrop_path: str | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.art_label = QLabel()
        self.art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art_label.setMinimumHeight(HERO_HEIGHT)
        layout.addWidget(self.art_label, 1)

        overlay = QWidget(self.art_label)
        overlay_layout = QVBoxLayout(overlay)
        overlay_layout.setContentsMargins(28, 28, 28, 24)
        overlay_layout.setSpacing(8)
        overlay_layout.addStretch(1)

        self.kicker_label = QLabel("DESTACADO")
        self.kicker_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px; font-weight: 700;"
            " letter-spacing: 2px; background: transparent;"
        )
        overlay_layout.addWidget(self.kicker_label)

        self.title_label = QLabel("")
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(
            f"color: {TEXT}; font-size: 30px; font-weight: 800; background: transparent;"
        )
        overlay_layout.addWidget(self.title_label)

        self.meta_label = QLabel("")
        self.meta_label.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 13px; background: transparent;"
        )
        overlay_layout.addWidget(self.meta_label)

        self.overview_label = QLabel("")
        self.overview_label.setWordWrap(True)
        self.overview_label.setMaximumWidth(640)
        self.overview_label.setStyleSheet(
            f"color: {TEXT}; font-size: 13px; background: transparent;"
        )
        overlay_layout.addWidget(self.overview_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.btn_play = QPushButton("▶ Reproducir")
        self.btn_play.setObjectName("primaryButton")
        self.btn_play.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_play.clicked.connect(self._on_play)
        buttons.addWidget(self.btn_play)
        self.btn_info = QPushButton("ⓘ Más información")
        self.btn_info.setObjectName("ghostButton")
        self.btn_info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_info.clicked.connect(self._on_info)
        buttons.addWidget(self.btn_info)
        buttons.addStretch(1)
        overlay_layout.addLayout(buttons)

        self._overlay = overlay
        self._fit_overlay()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit_overlay()
        self._repaint_artwork()

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def set_candidate(self, item: dict[str, Any] | None, meta_line: str = "") -> None:
        """Fija el contenido destacado (sin imagen: estado alternativo)."""
        self._item = dict(item) if isinstance(item, dict) else None
        if not self._item:
            self.title_label.setText("Tu cine en casa")
            self.meta_label.setText("")
            self.overview_label.setText(
                "Escanea tus carpetas de películas y series para empezar."
            )
            self.btn_play.setVisible(False)
            self.btn_info.setVisible(False)
            return
        self.btn_play.setVisible(True)
        self.btn_info.setVisible(True)
        title = str(self._item.get("title") or "Sin título")
        self.title_label.setText(title)
        self.meta_label.setText(meta_line)
        overview = str(self._item.get("overview") or "").strip()
        if len(overview) > 220:
            overview = overview[:217].rstrip() + "…"
        self.overview_label.setText(overview)
        # Estreno TMDB externo: no hay reproducción local; solo ficha.
        if self._item.get("external"):
            self.btn_play.setVisible(False)
            self.kicker_label.setText("ESTRENO DE CINE · TMDB")
            return
        is_series = "seasons" in self._item
        self.btn_play.setText("▶ Reanudar" if self._resume_available() else "▶ Reproducir")
        self.kicker_label.setText("SERIE DESTACADA" if is_series else "PELÍCULA DESTACADA")

    def set_artwork(self, pixmap: QPixmap | None) -> None:
        """Fija el arte ya resuelto por el llamante (pipeline)."""
        self._artwork = pixmap if pixmap is not None and not pixmap.isNull() else None
        self._repaint_artwork()

    def set_artwork_paths(self, poster_path: str | None, backdrop_path: str | None = None) -> None:
        """Contrato preparado para backdrops: hoy solo póster recortado."""
        self._poster_path = poster_path
        self._backdrop_path = backdrop_path

    def current_item(self) -> dict[str, Any] | None:
        return dict(self._item) if self._item is not None else None

    # ------------------------------------------------------------------
    # Internos
    # ------------------------------------------------------------------
    def _resume_available(self) -> bool:
        if not self._item:
            return False
        try:
            progress = self._item.get("progress_ms")
            duration = self._item.get("duration_ms")
            return bool(progress) and bool(duration) and int(progress) > 0
        except (TypeError, ValueError):
            return False

    def _on_play(self) -> None:
        if self._item is not None:
            self.play_requested.emit(dict(self._item))

    def _on_info(self) -> None:
        if self._item is not None:
            self.info_requested.emit(dict(self._item))

    def _fit_overlay(self) -> None:
        try:
            self._overlay.setGeometry(self.art_label.rect())
            self._overlay.raise_()
        except RuntimeError:
            pass

    def _repaint_artwork(self) -> None:
        size = self.art_label.size()
        width = max(1, size.width())
        height = max(1, size.height())
        canvas = QPixmap(width, height)
        canvas.fill(QColor(OCIO_BG))
        if self._artwork is None or self._artwork.isNull():
            # Sin imagen (sin póster, descarga fallida o interceptor):
            # fallback explícito y diseñado, nunca un lienzo vacío.
            self._paint_fallback(canvas, width, height)
        else:
            try:
                target_w = max(width, int(height * 16 / 9))
                scaled = self._artwork.scaled(
                    target_w,
                    height,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                painter = QPainter(canvas)
                x = max(0, (scaled.width() - width) // 2)
                painter.drawPixmap(0, 0, width, height, scaled, x, 0, width, height)
                gradient = QLinearGradient(0, height * 0.35, 0, height)
                gradient.setColorAt(0.0, QColor(10, 12, 20, 0))
                gradient.setColorAt(1.0, QColor(10, 12, 20, 235))
                painter.fillRect(0, 0, width, height, gradient)
                side = QLinearGradient(0, 0, width, 0)
                side.setColorAt(0.0, QColor(10, 12, 20, 200))
                side.setColorAt(0.45, QColor(10, 12, 20, 0))
                painter.fillRect(0, 0, width, height, side)
                painter.end()
            except (RuntimeError, ValueError, TypeError):
                pass
        try:
            self.art_label.setPixmap(canvas)
            return
        except RuntimeError:
            pass

    def _paint_fallback(self, canvas: QPixmap, width: int, height: int) -> None:
        """Fallback diseñado: degradado de acento + inicial del título.

        Se usa cuando el candidato no tiene imagen o su carga no prosperó
        (fichero ausente/ilegible, petición rechazada, resultado tardío
        descartado). Garantiza que el Hero nunca muestre un vacío plano.
        """
        try:
            from PySide6.QtCore import QRectF

            title = ""
            try:
                if isinstance(self._item, dict):
                    title = str(self._item.get("title") or "").strip()
            except (RuntimeError, AttributeError):
                title = ""
            initial = title[:1].upper() if title else "D"
            painter = QPainter(canvas)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            # Un solo fillRect con degradado cacheado (como en MediaCard).
            painter.fillRect(QRectF(0, 0, width, height), placeholder_gradient(height, 46))
            painter.setFont(placeholder_font(min(160, max(64, height // 3)), True))
            painter.setPen(QColor(TEXT))
            painter.drawText(
                QRectF(width * 0.55, 0, width * 0.45, height),
                Qt.AlignmentFlag.AlignCenter,
                initial,
            )
            painter.end()
        except (RuntimeError, ValueError, TypeError, AttributeError):
            pass
        try:
            self.art_label.setPixmap(canvas)
        except RuntimeError:
            pass
            pass
