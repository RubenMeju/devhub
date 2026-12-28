"""Cola musical visible: lista reutilizable + panel (diálogo).

- `QueueListWidget`: la lista en sí (doble clic salta, Supr quita).
  La comparten el diálogo de cola y el modo compacto estilo Winamp.
- `MusicQueuePanel`: diálogo NO modal (la música sigue sonando
  mientras se consulta/edita). Solo muestra y emite intenciones; la
  cola vive en `OcioTab` (`_music_queue`) y se refresca con
  `set_queue`. Todos los métodos son defensivos (nunca lanzan).
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, QSize, Signal
from PySide6.QtGui import QBrush, QFont, QIcon
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from core.textutils import queue_count_text
from ui.music_covers import track_row_icon
from ui.music_format import format_track_line, playing_marker
from ui.theme import ACCENT, BG

logger = logging.getLogger(__name__)


class QueueListWidget(QListWidget):
    """Lista de la cola: `set_queue` la puebla; doble clic salta."""

    jump_requested = Signal(int)  # índice de la cola
    remove_requested = Signal(int)  # índice de la cola
    reorder_requested = Signal(list)  # permutación de índices viejos

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.setObjectName("musicQueueList")
        self._tracks: list[dict[str, Any]] = []
        self._pos = -1
        self._playing = False
        self._item_texts: list[str] = []
        try:
            self.setIconSize(QSize(36, 36))
        except Exception as exc:  # noqa: BLE001 - tamaño por defecto si falla
            logger.debug("ui/music_queue_panel.py: fallo ignorado %r", exc)
        # Reordenar arrastrando (como cualquier playlist); el drop
        # emite la permutación para que la cola real se reordene.
        try:
            self.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        except Exception as exc:  # noqa: BLE001 - sin arrastre si Qt no lo da
            logger.debug("ui/music_queue_panel.py: fallo ignorado %r", exc)
        self.itemDoubleClicked.connect(self._on_item_double)
        try:
            self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            self.customContextMenuRequested.connect(self._context_menu)
        except Exception as exc:  # noqa: BLE001 - sin menú si Qt no lo da
            logger.debug("ui/music_queue_panel.py: fallo ignorado %r", exc)

    def _icon_for(self, track: dict[str, Any]) -> QIcon | None:
        # Helper único con caché acotada; hueco reservado si no hay cover
        # para que todas las filas midan lo mismo.
        return track_row_icon(self, track, 36)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            super().dropEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_queue_panel.py:dropEvent fallo ignorado: %r", exc)
            return
        try:
            order: list[int] = []
            for row in range(self.count()):
                item = self.item(row)
                if item is not None:
                    order.append(int(item.data(Qt.ItemDataRole.UserRole)))
            if sorted(order) == list(range(len(self._tracks))) and len(order) == len(self._tracks):
                if order != list(range(len(order))):
                    self.reorder_requested.emit(order)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_queue_panel.py:dropEvent fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    def _row_text(self, index: int) -> str:
        try:
            text = self._item_texts[index]
        except Exception:  # noqa: BLE001 - fila inexistente
            return ""
        if index == self._pos:
            return playing_marker(self._playing) + text
        return text

    def set_state(self, payload: Any) -> None:
        """Contrato MusicSurface: foto completa → marcador de fila."""
        try:
            data = payload if isinstance(payload, dict) else {}
            self.set_playing(bool(data.get("playing")))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_queue_panel.py:set_state fallo ignorado: %r", exc)

    def set_playing(self, playing: bool) -> None:
        """Actualiza solo el marcador de la fila actual (sin rebuild)."""
        try:
            new_val = bool(playing)
            if new_val == self._playing:
                return
            self._playing = new_val
            if 0 <= self._pos < self.count():
                item = self.item(self._pos)
                if item is not None:
                    item.setText(self._row_text(self._pos))
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_queue_panel.py:set_playing fallo ignorado: %r", exc)

    def _context_menu(self, pos: Any) -> None:
        try:
            item = self.itemAt(pos)
            if item is None:
                return
            idx = int(item.data(Qt.ItemDataRole.UserRole))
            menu = QMenu(self)
            act_jump = menu.addAction("Ir a la canción")
            act_remove = menu.addAction("Quitar de la cola")
            chosen = menu.exec(self.viewport().mapToGlobal(pos))
            if chosen is act_jump:
                self.jump_requested.emit(idx)
            elif chosen is act_remove:
                self.remove_requested.emit(idx)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/music_queue_panel.py:_context_menu fallo ignorado: %r", exc)

    def _row_label(self, track: dict[str, Any], i: int) -> str:
        """Texto base de una fila (formato único, ver ui.music_format)."""
        return format_track_line(track, i)

    def set_queue(
        self, tracks: list[dict[str, Any]], pos: int, playing: bool = False,
    ) -> None:
        """Reconstruye la lista (llamar tras cambios estructurales)."""
        try:
            self._tracks = [
                dict(t) for t in (tracks or []) if isinstance(t, dict)]
            self._playing = bool(playing)
            self._item_texts = []
            try:
                self._pos = int(pos)
            except (TypeError, ValueError):
                self._pos = -1
            self.clear()
            for i, track in enumerate(self._tracks):
                text = self._row_label(track, i)
                self._item_texts.append(text)
                item = QListWidgetItem(self._row_text(i))
                item.setToolTip(text)
                icon = self._icon_for(track)
                if icon is not None:
                    item.setIcon(icon)
                item.setData(Qt.ItemDataRole.UserRole, i)
                item.setData(Qt.ItemDataRole.UserRole + 1, text)
                if i == self._pos:
                    font = QFont(item.font())
                    font.setBold(True)
                    item.setFont(font)
                    # Fondo visible a tamaño pequeño (ventana compacta).
                    try:
                        from PySide6.QtGui import QColor

                        bg = QColor(ACCENT)
                        bg.setAlpha(70)
                        item.setBackground(bg)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/music_queue_panel.py:set_queue fallo ignorado: %r", exc)
                self.addItem(item)
            if 0 <= self._pos < len(self._tracks):
                self.setCurrentRow(self._pos)
                try:
                    self.scrollToItem(
                        self.item(self._pos),
                        QListWidget.ScrollHint.PositionAtCenter,
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/music_queue_panel.py:set_queue fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:set_queue fallo ignorado: %r", exc)

    def remove_at(self, index: int, pos: int) -> bool:
        """Quita la fila ``index`` sin reconstruir la lista.

        ``set_queue`` recrea todos los items (y repide iconos) por
        cada Supr: con colas grandes eso congela el hilo GUI. Aquí
        solo se retira un item; el resto conserva su icono y se
        repintan texto/marcador de las filas afectadas. Devuelve
        ``False`` si la lista no cuadra con la cola (el llamante
        hará la foto completa con ``set_queue``).
        """
        try:
            idx = int(index)
        except (TypeError, ValueError):
            return False
        try:
            if not (0 <= idx < len(self._tracks)):
                return False
            del self._tracks[idx]
            if 0 <= idx < len(self._item_texts):
                del self._item_texts[idx]
            self.takeItem(idx)
            try:
                self._pos = int(pos)
            except (TypeError, ValueError):
                self._pos = -1
            # Las filas tras idx cambian de número si no traen
            # track_no: recomputar solo su texto (sin iconos).
            for row in range(idx, len(self._tracks)):
                self._item_texts[row] = self._row_label(self._tracks[row], row)
            for row in range(self.count()):
                item = self.item(row)
                if item is None:
                    continue
                item.setData(Qt.ItemDataRole.UserRole, row)
                item.setText(self._row_text(row))
                item.setToolTip(self._item_texts[row])
                try:
                    font = QFont(item.font())
                    font.setBold(row == self._pos)
                    item.setFont(font)
                except Exception as exc:  # noqa: BLE001 - sin negrita si falla
                    logger.debug("ui/music_queue_panel.py: fallo ignorado %r", exc)
                try:
                    if row == self._pos:
                        from PySide6.QtGui import QColor

                        bg = QColor(ACCENT)
                        bg.setAlpha(70)
                        item.setBackground(bg)
                    else:
                        item.setBackground(QBrush())
                except Exception as exc:  # noqa: BLE001 - sin fondo si falla
                    logger.debug("ui/music_queue_panel.py: fallo ignorado %r", exc)
            if 0 <= self._pos < self.count():
                self.setCurrentRow(self._pos)
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: foto completa
            logger.debug("ui/music_queue_panel.py:remove_at fallo ignorado: %r", exc)
            return False

    def track_count(self) -> int:
        try:
            return len(self._tracks)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:track_count fallo ignorado: %r", exc)
            return 0

    def selected_index(self) -> int:
        try:
            item = self.currentItem()
            if item is None:
                return -1
            return int(item.data(Qt.ItemDataRole.UserRole))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:selected_index fallo ignorado: %r", exc)
            return -1

    def _on_item_double(self, item: QListWidgetItem) -> None:
        try:
            idx = int(item.data(Qt.ItemDataRole.UserRole))
            self.jump_requested.emit(idx)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:_on_item_double fallo ignorado: %r", exc)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        try:
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                idx = self.selected_index()
                if idx >= 0:
                    self.remove_requested.emit(idx)
                event.accept()
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:keyPressEvent fallo ignorado: %r", exc)
        try:
            super().keyPressEvent(event)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:keyPressEvent fallo ignorado: %r", exc)


class MusicQueuePanel(QDialog):
    """Diálogo de cola: envuelve `QueueListWidget` con acciones."""

    jump_requested = Signal(int)  # índice de la cola
    remove_requested = Signal(int)  # índice de la cola
    clear_requested = Signal()
    save_requested = Signal()  # guardar la cola como playlist .m3u8
    reorder_requested = Signal(list)  # permutación de índices viejos

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cola de reproducción")
        self.setMinimumSize(440, 340)
        self.resize(540, 440)
        # Reutilizable: se muestra/oculta sin destruirse por cierre.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setStyleSheet(f"QDialog {{ background-color: {BG}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 12)
        outer.setSpacing(10)

        self.count_label = QLabel("Cola vacía")
        self.count_label.setObjectName("musicQueueCount")
        outer.addWidget(self.count_label)

        self.list_widget = QueueListWidget(self)
        self.list_widget.jump_requested.connect(
            lambda idx: self.jump_requested.emit(int(idx)))
        self.list_widget.remove_requested.connect(
            lambda idx: self.remove_requested.emit(int(idx)))
        self.list_widget.reorder_requested.connect(
            lambda order: self.reorder_requested.emit(list(order)))
        outer.addWidget(self.list_widget, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_jump = QPushButton("▶ Reproducir")
        self.btn_jump.setObjectName("primaryButton")
        self.btn_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_jump.clicked.connect(lambda _=False: self._emit_jump())
        actions.addWidget(self.btn_jump)
        self.btn_remove = QPushButton("Quitar seleccionada")
        self.btn_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_remove.clicked.connect(lambda _=False: self._emit_remove())
        actions.addWidget(self.btn_remove)
        self.btn_clear = QPushButton("Limpiar cola")
        self.btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clear.clicked.connect(
            lambda _=False: self.clear_requested.emit())
        actions.addWidget(self.btn_clear)
        self.btn_save = QPushButton("Guardar como lista…")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.setToolTip("Guarda la cola actual como playlist .m3u8 en tu carpeta de música")
        self.btn_save.clicked.connect(
            lambda _=False: self.save_requested.emit())
        actions.addWidget(self.btn_save)
        actions.addStretch(1)
        self.btn_close = QPushButton("Cerrar")
        self.btn_close.clicked.connect(self.hide)
        actions.addWidget(self.btn_close)
        outer.addLayout(actions)

        hint = QLabel(
            "Doble clic o «Reproducir» salta a la canción · "
            "Supr quita la seleccionada · Arrastra para reordenar · "
            "Limpiar deja solo la actual.")
        hint.setObjectName("musicQueueHint")
        hint.setWordWrap(True)
        outer.addWidget(hint)

    # ------------------------------------------------------------------
    def set_queue(
        self, tracks: list[dict[str, Any]], pos: int, playing: bool = False,
    ) -> None:
        """Reconstruye la lista (llamar tras cambios estructurales)."""
        try:
            self.list_widget.set_queue(tracks, pos, bool(playing))
            self._sync_count_label()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:set_queue fallo ignorado: %r", exc)

    def _sync_count_label(self) -> None:
        """Refleja N y habilita acciones (usado tras set_queue/remove_at)."""
        try:
            n = self.list_widget.track_count()
            self.count_label.setText(
                queue_count_text(n) if n == 0
                else f"Cola de reproducción · {queue_count_text(n)}")
            has_tracks = n > 0
            self.btn_clear.setEnabled(has_tracks)
            self.btn_jump.setEnabled(has_tracks)
            self.btn_remove.setEnabled(has_tracks)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin reflejo si falla
            logger.debug("ui/music_queue_panel.py:_sync_count_label fallo ignorado: %r", exc)

    def remove_at(self, index: int, pos: int) -> bool:
        """Quita una pista sin reconstruir la lista (ver QueueListWidget)."""
        try:
            if not bool(self.list_widget.remove_at(index, pos)):
                return False
            self._sync_count_label()
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: foto completa
            logger.debug("ui/music_queue_panel.py:remove_at fallo ignorado: %r", exc)
            return False

    def _emit_jump(self) -> None:
        try:
            idx = self.list_widget.selected_index()
            if idx >= 0:
                self.jump_requested.emit(idx)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:_emit_jump fallo ignorado: %r", exc)

    def _emit_remove(self) -> None:
        try:
            idx = self.list_widget.selected_index()
            if idx >= 0:
                self.remove_requested.emit(idx)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/music_queue_panel.py:_emit_remove fallo ignorado: %r", exc)
