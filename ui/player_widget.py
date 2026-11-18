"""Reproductor multimedia integrado de DevHub (Fase 14, pestaña Ocio).

Arquitectura:
- Importación OPCIONAL de Qt Multimedia: si ``QMediaPlayer`` /
  ``QAudioOutput`` / ``QVideoWidget`` no están disponibles (distribuciones
  oficiales basadas en ``PySide6_Essentials``), el módulo sigue importándose
  sin romper DevHub y :class:`PlayerWidget` muestra un aviso con fallback.
- :class:`PlayerWidget` es el ÚNICO dueño de ``QMediaPlayer``: una sola
  reproducción activa, conexiones creadas una vez en ``__init__``, recursos
  liberados en :meth:`stop_and_save` / :meth:`shutdown`.
- La persistencia en ``media_history.json`` NO se hace aquí: el widget emite
  :attr:`save_progress` con ``{path,title,kind,progress_ms,duration_ms,
  year,subtitle}`` y es ``OcioTab`` quien llama a ``mark_watched()`` de
  forma segura (sin corromper el historial si el player falla).
- Lógica pura testeable sin Qt: :func:`format_time_ms`,
  :func:`should_throttled_save` y :const:`SAVE_INTERVAL_MS`.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ui.theme import ACCENT, ACCENT_HOVER, BG, BORDER, SURFACE, TEXT, TEXT_MUTED

try:  # Import opcional: las distribuciones oficiales no incluyen Multimedia.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_MULTIMEDIA = True
except ImportError:  # pragma: no cover - depende del entorno
    QAudioOutput = None  # type: ignore[assignment,misc]
    QMediaPlayer = None  # type: ignore[assignment,misc]
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_MULTIMEDIA = False


# Intervalo mínimo entre escrituras periódicas de progreso (ms de reloj).
SAVE_INTERVAL_MS = 7000


def format_time_ms(value_ms: int | None) -> str:
    """Formatea milisegundos como ``m:ss`` o ``h:mm:ss`` (``—`` sin datos)."""
    if value_ms is None:
        return "—"
    try:
        total_s = max(0, int(value_ms) // 1000)
    except (TypeError, ValueError):
        return "—"
    hours, rest = divmod(total_s, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def should_throttled_save(now_ms: float, last_save_ms: float | None) -> bool:
    """Indica si toca un guardado periódico (evita escrituras por frame)."""
    if last_save_ms is None:
        return True
    try:
        return (float(now_ms) - float(last_save_ms)) >= SAVE_INTERVAL_MS
    except (TypeError, ValueError):
        return True


def has_multimedia() -> bool:
    """Disponibilidad de Qt Multimedia en este entorno."""
    return bool(HAS_MULTIMEDIA)


class PlayerWidget(QWidget):
    """Vista de reproducción integrada (zona de vídeo + controles).

    Señales:
    - ``back_requested``: el usuario pulsa «Volver».
    - ``save_progress(dict)``: pide a ``OcioTab`` persistir
      ``{path,title,kind,progress_ms,duration_ms,year,subtitle}``.
    - ``error_message(str)``: error comprensible para mostrar en Ocio.
    - ``next_requested(dict)``: el usuario pulsa «Reproducir siguiente».
    """

    back_requested = Signal()
    save_progress = Signal(dict)
    error_message = Signal(str)
    next_requested = Signal(dict)
    stopped = Signal(dict)  # Detener expreso: guarda y la próxima vez reinicia

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._item: dict[str, Any] | None = None
        self._next_item: dict[str, Any] | None = None
        self._player: Any | None = None
        self._audio: Any | None = None
        self._video: Any | None = None
        self._duration_ms = 0
        self._position_ms = 0
        self._ended = False
        self._pending_resume_ms: int | None = None
        # H1: duración válida conocida (del historial) para no destruirla
        # mientras el backend aún no informa de la duración real.
        self._known_duration_ms: int | None = None
        # H2: parada en curso. QMediaPlayer.stop() resetea la posición a 0 y
        # las señales tardías (positionChanged/stateChanged) llegarían con
        # ese cero; el flag las ignora para no sobrescribir el progreso real.
        self._stopping = False
        self._last_save_wall_ms: float | None = None
        self._is_fullscreen = False
        self._muted_before = 0.7

        self._build_ui()
        if HAS_MULTIMEDIA:
            self._build_player()
        else:
            self._show_unavailable()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _btn(self, text: str, tooltip: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            btn.setToolTip(tooltip)
        return btn

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        # Barra superior: título + volver.
        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_label = QLabel("Sin reproducción")
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet(f"color: {TEXT}; font-size: 15px; font-weight: 700;")
        top.addWidget(self.title_label, 1)
        self.btn_back = self._btn("← Volver", "Volver a la biblioteca")
        self.btn_back.setObjectName("ghostButton")
        self.btn_back.clicked.connect(self._on_back)
        top.addWidget(self.btn_back, 0)
        outer.addLayout(top)

        # Zona de vídeo amplia con fondo oscuro.
        self.video_container = QWidget()
        self.video_container.setMinimumHeight(320)
        self.video_container.setStyleSheet(f"background-color: #000000; border: 1px solid {BORDER}; border-radius: 10px;")
        video_layout = QVBoxLayout(self.video_container)
        video_layout.setContentsMargins(0, 0, 0, 0)
        if HAS_MULTIMEDIA:
            self._video = QVideoWidget()
            self._video.setStyleSheet("background-color: #000000;")
            video_layout.addWidget(self._video)
        self.fallback_label = QLabel("")
        self.fallback_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.fallback_label.setWordWrap(True)
        self.fallback_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px; padding: 24px;")
        self.fallback_label.setVisible(False)
        video_layout.addWidget(self.fallback_label)
        outer.addWidget(self.video_container, 1)

        # Botón de siguiente episodio (solo visible al terminar).
        self.btn_next = self._btn("▶ Reproducir siguiente episodio")
        self.btn_next.setToolTip("Reproduce el siguiente episodio identificado en la biblioteca")
        self.btn_next.setStyleSheet(f"""
            QPushButton {{
                background-color: transparent;
                color: {ACCENT};
                border: 1px solid {ACCENT};
                border-radius: 6px;
                padding: 7px 12px;
                font-weight: 700;
                font-size: 12px;
            }}
            QPushButton:hover {{
                background-color: {ACCENT};
                color: #08111c;
            }}
        """)
        self.btn_next.setVisible(False)
        self.btn_next.clicked.connect(self._on_next_clicked)
        outer.addWidget(self.btn_next)

        # Barra de progreso + tiempos.
        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self.time_current = QLabel("0:00")
        self.time_current.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        seek_row.addWidget(self.time_current)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSingleStep(1000)
        self.seek_slider.setPageStep(10000)
        self.seek_slider.sliderMoved.connect(self._on_slider_moved)
        seek_row.addWidget(self.seek_slider, 1)
        self.time_total = QLabel("—")
        self.time_total.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        seek_row.addWidget(self.time_total)
        outer.addLayout(seek_row)

        # Controles.
        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.btn_play = self._btn("▶", "Reproducir / pausar")
        self.btn_play.setObjectName("primaryButton")
        self.btn_play.setFixedWidth(64)
        self.btn_play.clicked.connect(self.toggle_play)
        controls.addWidget(self.btn_play)
        self.btn_stop = self._btn("⏹", "Detener y guardar el progreso")
        self.btn_stop.clicked.connect(self.stop)
        controls.addWidget(self.btn_stop)
        self.btn_mute = self._btn("🔊", "Silenciar / activar sonido")
        self.btn_mute.clicked.connect(self.toggle_mute)
        controls.addWidget(self.btn_mute)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(70)
        self.volume_slider.setMaximumWidth(140)
        self.volume_slider.setToolTip("Volumen")
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        controls.addWidget(self.volume_slider)
        self.btn_fullscreen = self._btn("⛶", "Pantalla completa (Esc para salir)")
        self.btn_fullscreen.clicked.connect(self.toggle_fullscreen)
        controls.addWidget(self.btn_fullscreen)
        controls.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        controls.addWidget(self.status_label)
        outer.addLayout(controls)

        self.setStyleSheet(f"background-color: {BG};")
        # Atajo Esc para salir de pantalla completa.
        try:
            from PySide6.QtGui import QShortcut

            self._esc_shortcut = QShortcut(Qt.Key.Key_Escape, self)
            self._esc_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            self._esc_shortcut.activated.connect(self.exit_fullscreen)
        except Exception:
            self._esc_shortcut = None

    def _build_player(self) -> None:
        """Crea QMediaPlayer + QAudioOutput con conexiones únicas."""
        assert HAS_MULTIMEDIA and QMediaPlayer is not None
        self._player = QMediaPlayer(self)
        self._audio = QAudioOutput(self)
        try:
            self._audio.setVolume(0.7)
        except Exception:
            pass
        try:
            self._player.setAudioOutput(self._audio)
            self._player.setVideoOutput(self._video)
        except Exception:
            pass
        # Conexiones únicas (no se reconectan por item).
        try:
            self._player.positionChanged.connect(self._on_position_changed)
            self._player.durationChanged.connect(self._on_duration_changed)
            self._player.playbackStateChanged.connect(self._on_state_changed)
            self._player.mediaStatusChanged.connect(self._on_media_status)
            self._player.errorOccurred.connect(self._on_player_error)
        except Exception:
            pass

    def _show_unavailable(self) -> None:
        self.fallback_label.setText(
            "Reproductor integrado no disponible en este paquete.\n"
            "DevHub seguirá abriendo los vídeos con tu reproductor externo habitual."
        )
        self.fallback_label.setVisible(True)
        self.btn_play.setEnabled(False)
        self.btn_stop.setEnabled(False)
        self.seek_slider.setEnabled(False)

    # ------------------------------------------------------------------
    # Apertura / cierre
    # ------------------------------------------------------------------
    def open_item(
        self,
        item: dict[str, Any],
        resume_ms: int | None = None,
        next_item: dict[str, Any] | None = None,
        known_duration_ms: int | None = None,
    ) -> bool:
        """Abre ``item`` en el reproductor integrado.

        Devuelve ``False`` (sin lanzar excepciones) cuando no se puede
        reproducir dentro de DevHub: sin Multimedia, sin ruta o archivo
        inexistente. En esos casos ``OcioTab`` decide si aplica el fallback
        externo (solo sin Multimedia) o muestra el error ya emitido.

        H1: el guardado inicial usa ``resume_ms`` como posición y
        ``known_duration_ms`` (duración válida anterior) mientras el backend
        aún no informa; nunca sobrescribe el progreso previo con ceros.
        """
        self._ended = False
        self._stopping = False
        self.btn_next.setVisible(False)
        self._next_item = dict(next_item) if next_item else None
        self._item = dict(item)
        path = str(item.get("path") or "")
        title = str(item.get("title") or "Sin título")
        subtitle = str(item.get("episode_label") or item.get("subtitle") or "").strip()
        self.title_label.setText(f"{title} · {subtitle}" if subtitle else title)
        self.status_label.setText("")
        if not HAS_MULTIMEDIA or self._player is None:
            self.error_message.emit("Reproductor integrado no disponible en este paquete.")
            return False
        if not path or not Path(path).is_file():
            self.error_message.emit("El archivo ya no existe o fue eliminado de la biblioteca.")
            return False
        self._duration_ms = 0
        self._position_ms = 0
        self._last_save_wall_ms = None
        self._pending_resume_ms = None
        self._known_duration_ms = None
        if known_duration_ms is not None:
            try:
                known = int(known_duration_ms)
                self._known_duration_ms = known if known > 0 else None
            except (TypeError, ValueError):
                self._known_duration_ms = None
        if resume_ms is not None:
            try:
                resume = int(resume_ms)
                self._pending_resume_ms = resume if resume > 0 else None
            except (TypeError, ValueError):
                self._pending_resume_ms = None
        # H1: partir de la posición de reanudación para que el guardado
        # inicial conserve el progreso previo en lugar de ponerlo a cero.
        if self._pending_resume_ms:
            self._position_ms = self._pending_resume_ms
        try:
            self._player.setSource(QUrl.fromLocalFile(path))
            self._player.play()
        except Exception as exc:
            self.error_message.emit(f"No se pudo iniciar la reproducción: {exc}")
            return False
        # Registro de inicio (abierta, nunca vista por abrir): lo pide OcioTab.
        self._emit_save(force=True)
        return True

    def _emit_save(self, force: bool = False) -> None:
        """Emite ``save_progress`` con throttling salvo ``force=True``.

        H3: nunca emite para archivos inexistentes (evita registros
        espurios cuando el archivo se elimina durante la reproducción).
        H1: mientras el backend no informa duración, se usa la duración
        válida anterior en lugar de destruirla con ``None``.
        """
        if self._item is None:
            return
        path = str(self._item.get("path") or "")
        if not path or not Path(path).is_file():
            return
        now_wall = time.monotonic() * 1000.0
        if not force and not should_throttled_save(now_wall, self._last_save_wall_ms):
            return
        self._last_save_wall_ms = now_wall
        if self._duration_ms > 0:
            duration: int | None = self._duration_ms
        elif (self._known_duration_ms or 0) > 0:
            duration = self._known_duration_ms
        else:
            duration = None
        payload = {
            "path": str(self._item.get("path") or ""),
            "title": str(self._item.get("title") or ""),
            "kind": str(self._item.get("kind") or "movie"),
            "progress_ms": int(self._position_ms or 0),
            "duration_ms": int(duration) if duration else None,
            "year": self._item.get("year"),
            "subtitle": self._item.get("episode_label") or self._item.get("subtitle"),
        }
        try:
            self.save_progress.emit(dict(payload))
        except Exception:
            pass

    def stop_and_save(self) -> dict | None:
        """Detiene la reproducción guardando el progreso. Idempotente.

        H2: guarda la última posición válida ANTES de detener y activa
        ``_stopping`` para que las señales tardías del backend (posición
        reseteada a 0, estado Stopped) no la sobrescriban. No emite
        ``stopped``: Volver/cerrar conservan la reanudación (H6).
        """
        if self._item is None:
            return None
        self._emit_save(force=True)
        if self._player is not None:
            self._stopping = True
            try:
                self._player.stop()
            except Exception:
                self._stopping = False
        self.exit_fullscreen()
        payload = {
            "path": str(self._item.get("path") or ""),
            "progress_ms": int(self._position_ms or 0),
            "duration_ms": int(self._duration_ms) if self._duration_ms > 0 else None,
        }
        return payload

    def shutdown(self) -> None:
        """Guardado final + liberación (llamado al cerrar DevHub)."""
        try:
            self.stop_and_save()
        except Exception:
            pass
        try:
            if self._player is not None:
                self._player.setSource(QUrl())
        except Exception:
            pass
        self._item = None
        self._next_item = None

    # ------------------------------------------------------------------
    # Controles
    # ------------------------------------------------------------------
    def toggle_play(self) -> None:
        if self._player is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            if self._player.playbackState() == _P.PlaybackState.PlayingState:
                self._player.pause()
                self._emit_save(force=True)
            else:
                self._player.play()
        except Exception:
            pass

    def stop(self) -> None:
        """Detener expreso: guarda el progreso anterior y reinicia (H6).

        A diferencia de pausar/volver/cerrar (que conservan la posición),
        tras Detener la siguiente reproducción de ese contenido empieza
        desde cero: se emite ``stopped`` para que Ocio lo recuerde.
        H2: ``_stopping`` evita que las señales tardías guarden el cero.
        """
        if self._player is None:
            return
        self._emit_save(force=True)
        self._stopping = True
        try:
            self._player.stop()
        except Exception:
            self._stopping = False
            return
        if self._item is not None:
            try:
                self.stopped.emit(dict(self._item))
            except Exception:
                pass

    def toggle_mute(self) -> None:
        if self._audio is None:
            return
        try:
            muted = bool(self._audio.isMuted())
            if not muted:
                try:
                    self._muted_before = float(self._audio.volume())
                except Exception:
                    pass
            self._audio.setMuted(not muted)
            self.btn_mute.setText("🔇" if not muted else "🔊")
        except Exception:
            pass

    def toggle_fullscreen(self) -> None:
        if self._video is None:
            return
        try:
            if self._is_fullscreen:
                self.exit_fullscreen()
            else:
                self._video.setFullScreen(True)
                self._is_fullscreen = True
                self.status_label.setText("Pantalla completa (Esc para salir)")
        except Exception as exc:
            self.error_message.emit(f"No se pudo activar la pantalla completa: {exc}")

    def exit_fullscreen(self) -> None:
        if not self._is_fullscreen or self._video is None:
            return
        try:
            self._video.setFullScreen(False)
        except Exception:
            pass
        finally:
            self._is_fullscreen = False
            self.status_label.setText("")

    # ------------------------------------------------------------------
    # Slots internos
    # ------------------------------------------------------------------
    def _on_back(self) -> None:
        self.stop_and_save()
        self.back_requested.emit()

    def _on_next_clicked(self) -> None:
        if self._next_item is None:
            return
        nxt = dict(self._next_item)
        self.stop_and_save()
        self.next_requested.emit(nxt)

    def _on_slider_moved(self, value: int) -> None:
        if self._player is None:
            return
        try:
            self._player.setPosition(int(value))
            self._emit_save(force=True)
        except Exception:
            pass

    def _on_volume_changed(self, value: int) -> None:
        if self._audio is None:
            return
        try:
            self._audio.setVolume(max(0.0, min(1.0, int(value) / 100.0)))
            if int(value) > 0 and bool(self._audio.isMuted()):
                self._audio.setMuted(False)
                self.btn_mute.setText("🔊")
        except Exception:
            pass

    def _on_position_changed(self, position: int) -> None:
        # H2: durante la parada propia se ignora todo (el cero reseteado
        # por stop() no debe tocar ni la posición ni el historial).
        if self._stopping:
            return
        try:
            self._position_ms = max(0, int(position))
        except (TypeError, ValueError):
            return
        if not self.seek_slider.isSliderDown():
            self.seek_slider.setValue(self._position_ms)
        self.time_current.setText(format_time_ms(self._position_ms))
        self._emit_save(force=False)

    def _on_duration_changed(self, duration: int) -> None:
        # H2: ignorar duraciones tardías de una parada propia en curso.
        if self._stopping:
            return
        try:
            self._duration_ms = max(0, int(duration))
        except (TypeError, ValueError):
            self._duration_ms = 0
        if self._duration_ms > 0:
            self.seek_slider.setRange(0, self._duration_ms)
            self.time_total.setText(format_time_ms(self._duration_ms))
        else:
            self.seek_slider.setRange(0, 0)
            self.time_total.setText("—")
        # Aplicar reanudación pendiente cuando ya hay duración válida.
        if self._pending_resume_ms and self._duration_ms > 0 and self._player is not None:
            try:
                target = min(int(self._pending_resume_ms), self._duration_ms)
                if target > 0:
                    self._player.setPosition(target)
            except Exception:
                pass
            finally:
                self._pending_resume_ms = None
        self._emit_save(force=True)

    def _on_state_changed(self, _state: object) -> None:
        if self._player is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            playing = self._player.playbackState() == _P.PlaybackState.PlayingState
            paused = self._player.playbackState() == _P.PlaybackState.PausedState
            stopped_state = self._player.playbackState() == _P.PlaybackState.StoppedState
        except Exception:
            playing = False
            paused = False
            stopped_state = False
        if playing:
            # Nueva reproducción en marcha: volver a aceptar guardados.
            self._stopping = False
        self.btn_play.setText("⏸" if playing else "▶")
        if paused:
            # Pausa conserva la posición: guardar una vez.
            self._emit_save(force=True)
        elif stopped_state and self._stopping:
            # H2: parada propia ya guardada antes de stop(): consumir el
            # flag sin persistir el cero reseteado.
            self._stopping = False
        # Nota: en Stopped ajeno (p. ej. tras EndOfMedia) no se guarda:
        # ese camino ya persistió su posición y así nunca se escribe un 0.

    def _on_media_status(self, status: object) -> None:
        try:
            from PySide6.QtMultimedia import QMediaPlayer as _P

            if status == _P.MediaStatus.EndOfMedia:
                self._ended = True
                self._emit_save(force=True)
                if self._next_item is not None:
                    self.btn_next.setVisible(True)
                    self.status_label.setText("Episodio terminado: puedes reproducir el siguiente.")
                else:
                    self.status_label.setText("Reproducción terminada.")
        except Exception:
            pass

    def _on_player_error(self, error: object, error_string: str = "") -> None:
        message = str(error_string or "Formato no compatible o archivo dañado.")
        self.status_label.setText(f"Error: {message}")
        # Guardar lo avanzado antes de informar (nunca corrompe historial:
        # OcioTab hace mark_watched dentro de try/except).
        self._emit_save(force=True)
        self.error_message.emit(f"No se puede reproducir este archivo dentro de DevHub. {message}")
