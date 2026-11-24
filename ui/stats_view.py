"""Vista de Estadísticas dentro de Ocio (Fase B).

``StatsView``: tarjetas + gráfica semanal (QPainter, tokens de
``ui.theme``) + episodios por serie (retroactivo). Sin QtCharts, sin
atajos, sin pestaña global.

``StatsLoader`` (QThread): lee ``watch_sessions.jsonl`` + historial y
calcula ``core.stats.compute_stats`` fuera del hilo de UI.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.theme import ACCENT, BORDER, OCIO_BG, SURFACE, TEXT, TEXT_MUTED


def _fmt_hours(hours: float) -> str:
    try:
        return f"{float(hours):.1f} h".replace(".", ",")
    except (TypeError, ValueError):
        return "0,0 h"


class WeekChart(QWidget):
    """Barras de los últimos 7 días. Solo QPainter + tokens del tema."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buckets: list[dict[str, Any]] = []
        self.setMinimumHeight(150)

    def set_buckets(self, buckets: list[dict[str, Any]]) -> None:
        self._buckets = list(buckets or [])
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        buckets = self._buckets
        if not buckets:
            return
        try:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            width = max(1, self.width())
            height = max(1, self.height())
            label_h = 18
            top_pad = 8
            plot_h = max(10, height - label_h - top_pad - 6)
            try:
                peak = max(float(b.get("seconds") or 0) for b in buckets)
            except (TypeError, ValueError):
                peak = 0.0
            if peak <= 0:
                peak = 1.0
            slot = width / max(1, len(buckets))
            bar_w = max(8.0, min(44.0, slot * 0.55))
            for i, bucket in enumerate(buckets):
                try:
                    seconds = float(bucket.get("seconds") or 0)
                except (TypeError, ValueError):
                    seconds = 0.0
                frac = min(1.0, seconds / peak)
                bar_h = max(2.0 if seconds > 0 else 0.0, frac * plot_h)
                x = slot * i + (slot - bar_w) / 2.0
                y = top_pad + (plot_h - bar_h)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(ACCENT))
                painter.drawRoundedRect(
                    int(x), int(y), int(bar_w), int(bar_h), 4, 4
                )
                try:
                    day = str(bucket.get("date") or "")[8:10] or "··"
                except Exception:
                    day = "··"
                painter.setPen(QColor(TEXT_MUTED))
                painter.drawText(
                    int(slot * i), height - label_h, int(slot), label_h,
                    Qt.AlignmentFlag.AlignCenter, day,
                )
            painter.end()
        except Exception:
            pass


class StatsLoader(QThread):
    """Carga sesiones + historial y calcula estadísticas en 2º plano."""

    stats_ready = Signal(dict)
    stats_failed = Signal(str)

    def __init__(
        self,
        media_manager: Any,
        parent: Any = None,
        sessions_path: Path | str | None = None,
    ) -> None:
        super().__init__(parent)
        self._media_manager = media_manager
        self._sessions_path = sessions_path
        self._token = 0

    def claim(self) -> int:
        """Marca una carga como vigente; resultados viejos se ignoran."""
        self._token += 1
        return self._token

    def run(self) -> None:  # noqa: N802 - Qt API
        token = self._token
        try:
            from core import stats as _stats
            from core import watch_sessions as _ws

            sessions = _ws.read_sessions(self._sessions_path)
            history: list[dict[str, Any]] = []
            manager = self._media_manager
            if manager is not None:
                try:
                    history = list(manager.get_history(limit=100000) or [])
                except Exception:
                    history = []
            result = _stats.compute_stats(sessions, history)
            if token != self._token:
                return
            self.stats_ready.emit(dict(result))
        except Exception as exc:
            try:
                if token == self._token:
                    self.stats_failed.emit(str(exc))
            except Exception:
                pass


class StatsView(QWidget):
    """Contenido de la sección Estadísticas (dentro de OcioStack)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ocioStatsView")
        self._cards: dict[str, QLabel] = {}
        self._sub_cards: dict[str, QLabel] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(12)

        title = QLabel("Estadísticas")
        title.setStyleSheet(f"color: {TEXT}; font-size: 20px; font-weight: 700;")
        root.addWidget(title)
        self._subtitle = QLabel("Tus horas de visionado, locales y privadas.")
        self._subtitle.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self._subtitle.setWordWrap(True)
        root.addWidget(self._subtitle)

        cards_row = QHBoxLayout()
        cards_row.setSpacing(10)
        for key, label in (
            ("total", "Horas totales"),
            ("week", "Esta semana"),
            ("streak", "Racha actual"),
            ("top", "Más vista"),
        ):
            card, value, sub = self._make_card(label)
            self._cards[key] = value
            self._sub_cards[key] = sub
            cards_row.addWidget(card, 1)
        root.addLayout(cards_row)

        week_box = self._make_panel("Últimos 7 días")
        self._chart = WeekChart()
        week_box.layout().addWidget(self._chart)
        root.addWidget(week_box)

        retro_box = self._make_panel("Episodios vistos por serie")
        self._retro_note = QLabel(
            "Datos retroactivos de tu historial: no incluyen horas anteriores. "
            "Las horas se registran desde que se instaló esta versión."
        )
        self._retro_note.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 11px;"
        )
        self._retro_note.setWordWrap(True)
        retro_box.layout().addWidget(self._retro_note)
        self._retro_list = QLabel("—")
        self._retro_list.setStyleSheet(f"color: {TEXT}; font-size: 13px;")
        self._retro_list.setWordWrap(True)
        retro_box.layout().addWidget(self._retro_list)
        root.addWidget(retro_box)
        root.addStretch(1)

        self._empty = QLabel(
            "Empieza a ver algo y aquí verás tus estadísticas."
        )
        self._empty.setStyleSheet(
            f"color: {TEXT_MUTED}; font-size: 14px; font-weight: 600;"
        )
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.setVisible(False)
        root.addWidget(self._empty)

    def _make_card(self, label: str) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background-color: {SURFACE}; "
            f"border: 1px solid {BORDER}; border-radius: 12px; }}"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        caption = QLabel(label)
        caption.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        value = QLabel("—")
        value.setStyleSheet(f"color: {TEXT}; font-size: 18px; font-weight: 700;")
        sub = QLabel("")
        sub.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        sub.setWordWrap(True)
        layout.addWidget(caption)
        layout.addWidget(value)
        layout.addWidget(sub)
        return card, value, sub

    def _make_panel(self, title: str) -> QFrame:
        panel = QFrame()
        panel.setStyleSheet(
            f"QFrame {{ background-color: {SURFACE}; "
            f"border: 1px solid {BORDER}; border-radius: 12px; }}"
        )
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        head = QLabel(title)
        head.setStyleSheet(f"color: {TEXT}; font-size: 14px; font-weight: 700;")
        layout.addWidget(head)
        return panel

    def set_loading(self) -> None:
        for value in self._cards.values():
            try:
                value.setText("…")
            except RuntimeError:
                pass
        try:
            self._empty.setVisible(False)
        except RuntimeError:
            pass

    def set_stats(self, data: dict[str, Any]) -> None:
        try:
            data = dict(data or {})
        except Exception:
            data = {}
        empty = not bool(data.get("has_sessions"))
        try:
            self._empty.setVisible(empty)
        except RuntimeError:
            pass
        try:
            self._cards["total"].setText(_fmt_hours(data.get("total_hours", 0)))
            self._sub_cards["total"].setText(
                f"Semana {_fmt_hours(data.get('week_hours', 0))} · "
                f"Mes {_fmt_hours(data.get('month_hours', 0))} · "
                f"Año {_fmt_hours(data.get('year_hours', 0))}"
            )
            self._cards["week"].setText(_fmt_hours(data.get("week_hours", 0)))
            week_secs = float(data.get("week_seconds") or 0)
            self._sub_cards["week"].setText(f"{int(week_secs // 60)} min")
            streak = int(data.get("streak_current") or 0)
            best = int(data.get("streak_best") or 0)
            self._cards["streak"].setText(
                f"{streak} {'día' if streak == 1 else 'días'}"
            )
            self._sub_cards["streak"].setText(f"Mejor racha: {best}")
            top = data.get("most_watched") or {}
            title = str(top.get("title") or "—")
            kind = str(top.get("kind") or "")
            kind_txt = "Serie" if kind == "series" else ("Película" if kind == "movie" else "")
            self._cards["top"].setText(title if len(title) <= 24 else title[:23] + "…")
            hours = _fmt_hours(top.get("hours", 0))
            self._sub_cards["top"].setText(
                f"{kind_txt} · {hours}".strip(" ·") if kind_txt else hours
            )
            self._chart.set_buckets(data.get("buckets_7d") or [])
            shows = data.get("episodes_by_show") or []
            if shows:
                lines = [f"{r.get('show')}: {r.get('episodes')} epis." for r in shows[:10]]
                self._retro_list.setText("\n".join(lines))
            else:
                self._retro_list.setText("Aún no hay series registradas.")
        except (RuntimeError, TypeError, ValueError, AttributeError):
            pass
