"""Subsistema de ``PlayerWidget`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.player_widget``: mismos metodos y
contratos; ``PlayerWidget`` compone este mixin y la API/
señales publicas no cambian.
"""

from __future__ import annotations

from ui.player_host import PlayerHostAttrs

import logging
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtWidgets import (
    QMenu,
    QWidget,
)

from ui.player_helpers import (  # noqa: F401
    AUDIO_OUTPUT_DEFAULT,
    FS_WATCHDOG_RETRY_MS,
    INHIBIT_RELEASE_GRACE_MS,
    MANUAL_SEEK_THROTTLE_MS,
    RESUME_CONFIRM_RATIO,
    RESUME_CONFIRM_TOLERANCE_MS,
    RESUME_TIMEOUT_MS,
    SESSION_HEARTBEAT_MS,
    SKIP_MS,
    _PLAYER_KEY_ACTIONS,
    _action_style,
    audio_device_id_str,
    audio_device_label,
    build_dropped_item,
    extract_dropped_media_path,  # noqa: F401 - re-export
    extract_dropped_video_path,
    find_sidecar_subtitle,
    format_fs_title,
    has_multimedia,  # noqa: F401 - re-export (pw.has_multimedia)
    is_supported_audio_path,  # noqa: F401 - re-export
    is_supported_media_path,  # noqa: F401 - re-export
    is_supported_video_path,  # noqa: F401 - re-export
    pick_track_by_language,
    player_button_qss,  # noqa: F401 - re-export
    should_throttled_save,
)
from ui.theme import (
    BORDER,
    SURFACE,
    SURFACE_ALT,
    TEXT,
    TEXT_MUTED,
)

logger = logging.getLogger("ui.player_widget")  # namespace histórico (Fase C)

try:  # Import opcional: las distribuciones oficiales no incluyen Multimedia.
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget

    HAS_MULTIMEDIA = True
except ImportError:  # pragma: no cover - depende del entorno
    QAudioOutput = None  # type: ignore[assignment,misc]
    QMediaPlayer = None  # type: ignore[assignment,misc]
    QVideoWidget = None  # type: ignore[assignment,misc]
    HAS_MULTIMEDIA = False


class PlayerTracksMixin(PlayerHostAttrs):
    def _refresh_mute_icon(self) -> None:
        """Sincroniza el icono de mute con el estado real (solo visual)."""
        from ui.icons import set_button_icon

        try:
            muted = bool(self._audio is not None and self._audio.isMuted())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_refresh_mute_icon fallo ignorado: %r", exc)
            muted = False
        try:
            if not set_button_icon(
                self.btn_mute, "volume_muted" if muted else "volume", size_px=26
            ):
                self.btn_mute.setText("Silenciar" if muted else "Sonido")
            else:
                self.btn_mute.setText("")
            self.btn_mute.setToolTip("Activar sonido (M)" if muted else "Silenciar (M)")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_refresh_mute_icon fallo ignorado: %r", exc)

    def _show_track_menu_from_button(self, button=None) -> None:
        """Abre el menú de pistas ya existente anclado al botón (sin lógica nueva)."""
        try:
            menu = self._build_track_menu()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_track_menu_from_button fallo ignorado: %r", exc)
            return
        try:
            anchor = button if button is not None else self.btn_tracks
            pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
            menu.exec(pos)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_track_menu_from_button fallo ignorado: %r", exc)
        finally:
            # Fase 1: sin esto cada apertura dejaba un QMenu hijo vivo.
            try:
                menu.deleteLater()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/player_tracks.py:_show_track_menu_from_button fallo ignorado: %r", exc
                )

    NO_TRACKS_TEXT = "No disponible"

    OFF_TEXT = "Desactivados"

    _TRACK_MENU_PROP = "devhubTrackMenu"

    @staticmethod
    def _track_label(track: object, index: int, kind: str) -> str:
        """Etiqueta honesta para una pista del backend (sin inventar).

        Prueba ``label``/idioma/``id`` de forma defensiva; si la pista
        no expone nada útil, cae a ``"Pista N"`` numerada. ``kind`` es
        ``"audio"`` o ``"subs"`` para el fallback.
        """
        prefix = "Audio" if kind == "audio" else "Subtítulo"
        try:
            for attr in ("label", "description", "name", "title"):
                value = getattr(track, attr, None)
                if callable(value):
                    try:
                        value = value()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/player_tracks.py:_track_label fallo ignorado: %r", exc)
                        continue
                if isinstance(value, str) and value.strip():
                    return value.strip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_track_label fallo ignorado: %r", exc)
        try:
            lang = getattr(track, "language", None)
            if callable(lang):
                try:
                    lang = lang()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_tracks.py:_track_label fallo ignorado: %r", exc)
                    lang = None
            if lang is not None:
                text = str(lang).strip()
                if text:
                    return f"{prefix} {index + 1} ({text})"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_track_label fallo ignorado: %r", exc)
        try:
            track_id = getattr(track, "id", None)
            if callable(track_id):
                try:
                    track_id = track_id()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_tracks.py:_track_label fallo ignorado: %r", exc)
                    track_id = None
            if isinstance(track_id, int) and track_id >= 0:
                return f"{prefix} {index + 1} (id {track_id})"
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_track_label fallo ignorado: %r", exc)
        return f"{prefix} {index + 1}"

    @staticmethod
    def _unique_track_labels(
        entries: list[tuple[int, str]],
    ) -> list[tuple[int, str]]:
        """Desambigua etiquetas duplicadas solo cuando es necesario.

        Las etiquetas únicas se devuelven intactas. Ante colisión se
        añade un sufijo neutro basado en el índice (``" · N"``), sin
        inventar idiomas ni metadatos.
        """
        try:
            counts: dict[str, int] = {}
            for _, label in entries:
                counts[label] = counts.get(label, 0) + 1
            result: list[tuple[int, str]] = []
            for track_index, label in entries:
                if counts.get(label, 0) <= 1:
                    result.append((int(track_index), str(label)))
                else:
                    result.append((int(track_index), f"{label} · {int(track_index) + 1}"))
            return result
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_unique_track_labels fallo ignorado: %r", exc)
            return list(entries)

    def _current_track_data(
        self,
    ) -> tuple[list[tuple[int, str]], list[tuple[int, str]], int | None, int | None]:
        """Lee las pistas reales del backend (sin caché persistente).

        Devuelve ``(audio, subs, active_audio, active_subs)`` donde las
        listas son ``[(track_index, label)]`` ya desambiguadas. Sin
        Multimedia, sin player o sin pistas: listas vacías y activos a
        ``None``. Nunca lanza ni persiste nada.
        """
        if not HAS_MULTIMEDIA or self._player is None:
            return [], [], None, None
        try:
            audio_tracks = list(self._player.audioTracks() or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_current_track_data fallo ignorado: %r", exc)
            audio_tracks = []
        try:
            subs_tracks = list(self._player.subtitleTracks() or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_current_track_data fallo ignorado: %r", exc)
            subs_tracks = []
        try:
            active_audio: int | None = int(self._player.activeAudioTrack())
        except (TypeError, ValueError):
            active_audio = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_current_track_data fallo ignorado: %r", exc)
            active_audio = None
        try:
            active_subs: int | None = int(self._player.activeSubtitleTrack())
        except (TypeError, ValueError):
            active_subs = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_current_track_data fallo ignorado: %r", exc)
            active_subs = None
        # activeTrack() puede devolver -1/None cuando no hay selección.
        if active_audio is not None and active_audio < 0:
            active_audio = None
        if active_subs is not None and active_subs < 0:
            active_subs = None
        try:
            audio_entries = self._unique_track_labels(
                [(i, self._track_label(t, i, "audio")) for i, t in enumerate(audio_tracks)]
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_current_track_data fallo ignorado: %r", exc)
            audio_entries = []
        try:
            subs_entries = self._unique_track_labels(
                [(i, self._track_label(t, i, "subs")) for i, t in enumerate(subs_tracks)]
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_current_track_data fallo ignorado: %r", exc)
            subs_entries = []
        return audio_entries, subs_entries, active_audio, active_subs

    def _reset_track_combos(self) -> None:
        """Limpia la caché de pistas (compat: ya no hay selectores).

        Se conserva el nombre porque ``open_item`` la invoca al cambiar
        de contenido. El menú contextual lee el backend en cada
        apertura, así que basta con olvidar lo anterior.
        """
        try:
            self._cached_audio_entries = []
            self._cached_subs_entries = []
            self._cached_active_audio = None
            self._cached_active_subs = None
            # Nueva fuente: las pistas preferidas se reaplican al cargar.
            self._track_prefs_applied_source = None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_reset_track_combos fallo ignorado: %r", exc)

    def _refresh_track_combos(self) -> None:
        """Actualiza la caché con las pistas reales del backend.

        Se llama al cargar el medio y ante ``tracksChanged``. No toca
        la reproducción, el progreso ni el historial. Nunca lanza.
        """
        try:
            audio, subs, active_audio, active_subs = self._current_track_data()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_refresh_track_combos fallo ignorado: %r", exc)
            return
        try:
            self._cached_audio_entries = audio
            self._cached_subs_entries = subs
            self._cached_active_audio = active_audio
            self._cached_active_subs = active_subs
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_refresh_track_combos fallo ignorado: %r", exc)

    def _on_tracks_changed(self) -> None:
        # Gapless: las pistas del tema precargado no son las actuales.
        if not self._sender_is_active_player():
            return
        try:
            self._refresh_track_combos()
            self._apply_preferred_tracks()
            self._refresh_output_button()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_on_tracks_changed fallo ignorado: %r", exc)

    def _track_language_texts(self) -> tuple[list[str], list[str]]:
        """Textos de idioma de las pistas actuales (audio, subtítulos).

        Lee ``language()`` defensivamente (como ``_track_label``) y cae a
        la etiqueta visible. Sin backend: listas vacías. Nunca lanza.
        """
        if not HAS_MULTIMEDIA or self._player is None:
            return [], []

        def _texts(tracks, kind: str) -> list[str]:
            out: list[str] = []
            for index, track in enumerate(tracks or []):
                text = ""
                try:
                    lang = getattr(track, "language", None)
                    if callable(lang):
                        lang = lang()
                    if lang is not None:
                        text = str(lang).strip()
                except Exception as exc:  # noqa: BLE001 - nunca lanza
                    logger.debug("ui/player_tracks.py:_track_language_texts ignorado: %r", exc)
                    text = ""
                if not text:
                    try:
                        text = str(self._track_label(track, index, kind) or "")
                    except Exception:  # noqa: BLE001 - nunca lanza
                        text = ""
                out.append(text)
            return out

        try:
            audio_texts = _texts(self._player.audioTracks(), "audio")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug("ui/player_tracks.py:_track_language_texts audio ignorado: %r", exc)
            audio_texts = []
        try:
            subs_texts = _texts(self._player.subtitleTracks(), "subs")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug("ui/player_tracks.py:_track_language_texts subs ignorado: %r", exc)
            subs_texts = []
        return audio_texts, subs_texts

    def _preferred_tracks_source_key(self) -> str:
        """Clave de la fuente actual para aplicar las preferencias 1 vez."""
        try:
            if self._player is not None:
                url = self._player.source()
                to_local = getattr(url, "toLocalFile", None)
                if callable(to_local):
                    key = str(to_local() or "")
                    if key:
                        return key
                key = str(url or "")
                if key:
                    return key
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug("ui/player_tracks.py:_preferred_tracks_source_key ignorado: %r", exc)
        try:
            item = self._item if isinstance(getattr(self, "_item", None), dict) else {}
            return str(item.get("path") or "")
        except Exception:  # noqa: BLE001 - nunca lanza
            return ""

    def _apply_preferred_tracks(self, *, force: bool = False) -> None:
        """Aplica idioma de audio/subtítulos preferido una vez por fuente.

        Audio con código: primera pista que casa (sin match, no tocar).
        Subs ``off``: desactivados; con código: match o desactivados;
        ``auto``: no tocar. La selección manual posterior manda (guarda
        por fuente; ``force`` solo desde Ajustes). Nunca lanza.
        """
        try:
            if not HAS_MULTIMEDIA or self._player is None:
                return
            source_key = self._preferred_tracks_source_key()
            if (
                not force
                and source_key
                and source_key == getattr(self, "_track_prefs_applied_source", None)
            ):
                return
            try:
                from core.config import (
                    sanitize_subtitle_preference,
                    sanitize_track_language,
                )

                audio_code = sanitize_track_language(getattr(self, "_preferred_audio_language", ""))
                subs_pref = sanitize_subtitle_preference(
                    getattr(self, "_preferred_subtitle_preference", "auto")
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
                logger.debug(
                    "ui/player_tracks.py:_apply_preferred_tracks saneado ignorado: %r", exc
                )
                return
            if audio_code or subs_pref != "auto":
                audio_texts, subs_texts = self._track_language_texts()
                if audio_code and audio_texts:
                    idx = pick_track_by_language(audio_texts, audio_code)
                    if idx is not None:
                        self._player.setActiveAudioTrack(idx)
                if subs_pref == "off":
                    self._player.setActiveSubtitleTrack(-1)
                elif subs_pref != "auto":
                    idx = pick_track_by_language(subs_texts, subs_pref)
                    self._player.setActiveSubtitleTrack(idx if idx is not None else -1)
            if source_key:
                self._track_prefs_applied_source = source_key
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug("ui/player_tracks.py:_apply_preferred_tracks fallo ignorado: %r", exc)

    def set_preferred_track_languages(self, audio_language: Any, subtitle_preference: Any) -> None:
        """Aplica las preferencias de idioma de pistas. Nunca lanza.

        OcioTab la llama al abrir (media.audio_language /
        subtitle_preference) y Ajustes en caliente (fuerza reaplicación
        sobre la reproducción actual).
        """
        try:
            from core.config import (
                sanitize_subtitle_preference,
                sanitize_track_language,
            )

            self._preferred_audio_language = sanitize_track_language(audio_language)
            self._preferred_subtitle_preference = sanitize_subtitle_preference(subtitle_preference)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug("ui/player_tracks.py:set_preferred_track_languages ignorado: %r", exc)
            return
        try:
            self._apply_preferred_tracks(force=True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/player_tracks.py:set_preferred_track_languages fallo ignorado: %r", exc
            )

    def _select_audio_track(self, track_index: int) -> None:
        """Activa una pista de audio real sin reiniciar la reproducción."""
        if not HAS_MULTIMEDIA or self._player is None:
            return
        try:
            index = int(track_index)
        except (TypeError, ValueError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_track fallo ignorado: %r", exc)
            return
        if index < 0:
            return
        # Etiqueta elegida (para el tooltip del botón de audio): se lee
        # antes de cambiar, cuando el índice aún casa con la lista.
        chosen_label: str | None = None
        try:
            entries, _subs, _active, _active_subs = self._current_track_data()
            chosen_label = next((str(lbl) for idx, lbl in entries if int(idx) == index), None)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_track etiqueta fallo ignorado: %r", exc)
        try:
            self._player.setActiveAudioTrack(index)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_track fallo ignorado: %r", exc)
            return
        try:
            self._refresh_output_button(active_audio_label=chosen_label)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_track tooltip fallo ignorado: %r", exc)

    def _select_subtitle_track(self, track_index: int) -> None:
        """Activa una pista de subtítulos (``-1`` = Desactivados)."""
        if not HAS_MULTIMEDIA or self._player is None:
            return
        try:
            index = int(track_index)
        except (TypeError, ValueError):
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_subtitle_track fallo ignorado: %r", exc)
            return
        try:
            self._player.setActiveSubtitleTrack(index)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_subtitle_track fallo ignorado: %r", exc)

    # -- capítulos, siguiente de carpeta y temporizador (Fase 3) -----
    def _chapter_starts(self) -> list[tuple[int, str]]:
        """Capítulos actuales ``[(inicio_ms, título)]`` (vacío si no hay)."""
        try:
            getter = getattr(self, "chapters", None)
            if callable(getter):
                return [(int(s), str(t)) for s, t in (getter() or [])]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_tracks.py:_chapter_starts fallo ignorado: %r", exc)
        return []

    def _chapter_target(self, delta: int) -> int | None:
        """Inicio del capítulo anterior/siguiente, o None si no existe."""
        try:
            starts = [s for s, _t in self._chapter_starts()]
            if not starts:
                return None
            pos = int(getattr(self, "_position_ms", 0) or 0)
            if int(delta) > 0:
                for start in starts:
                    if start > pos + 1000:
                        return int(start)
                return None
            # Anterior: si van >2 s dentro del capítulo actual, a su inicio;
            # si no, al anterior (o al 0 en el primero).
            current = 0
            for start in starts:
                if start <= pos:
                    current = int(start)
            if pos - current > 2000:
                return int(current)
            prev = [s for s in starts if s < current]
            return int(prev[-1]) if prev else 0
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin destino
            logger.debug("ui/player_tracks.py:_chapter_target fallo ignorado: %r", exc)
            return None

    def _select_chapter_delta(self, delta: int) -> None:
        """Salta al capítulo anterior/siguiente sin reiniciar el medio."""
        try:
            target = self._chapter_target(int(delta))
            if target is None:
                return
            pos = int(getattr(self, "_position_ms", 0) or 0)
            seeker = getattr(self, "seek_by", None)
            if callable(seeker):
                seeker(int(target) - int(pos))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el menú no rompe
            logger.debug("ui/player_tracks.py:_select_chapter_delta fallo ignorado: %r", exc)

    def _folder_next_path(self) -> str:
        """Siguiente vídeo soportado de la carpeta actual (orden natural)."""
        try:
            import re
            from pathlib import Path as _Path

            item = self._item if isinstance(getattr(self, "_item", None), dict) else {}
            current = str(item.get("path") or "")
            parent = _Path(current).parent
            if not current or not str(parent):
                return ""
            names = []
            for child in parent.iterdir():
                try:
                    if child.is_file() and is_supported_video_path(str(child)):
                        names.append(child)
                except Exception as exc:  # noqa: BLE001 - archivo ilegible: se salta
                    logger.debug("ui/player_tracks.py:_folder_next_path archivo ignorado: %r", exc)
                    continue

            def _natural(p):  # type: ignore[no-untyped-def]
                parts = re.split(r"(\d+)", p.name.lower())
                return [int(x) if x.isdigit() else x for x in parts]

            names.sort(key=_natural)
            current_name = _Path(current).name.lower()
            for index, child in enumerate(names):
                if child.name.lower() == current_name and index + 1 < len(names):
                    return str(names[index + 1])
            return ""
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin siguiente
            logger.debug("ui/player_tracks.py:_folder_next_path fallo ignorado: %r", exc)
            return ""

    def _open_folder_next(self) -> None:
        """Abre el siguiente vídeo de la carpeta (sin autoplay)."""
        try:
            path = self._folder_next_path()
            if not path:
                return
            opener = getattr(self, "open_item", None)
            if callable(opener):
                opener(build_dropped_item(path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el menú no rompe
            logger.debug("ui/player_tracks.py:_open_folder_next fallo ignorado: %r", exc)

    def _sleep_timer_obj(self):  # type: ignore[no-untyped-def]
        """QTimer de apagado (perezoso, hijo del widget)."""
        timer = getattr(self, "_sleep_q_timer", None)
        if timer is None:
            from PySide6.QtCore import QTimer

            timer = QTimer(self._qwidget())
            timer.setSingleShot(True)
            try:
                timer.timeout.connect(self._on_sleep_timer_timeout)
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug("ui/player_tracks.py:_sleep_timer_obj connect fallo ignorado: %r", exc)
            self._sleep_q_timer = timer
        return timer

    def sleep_timer_minutes(self) -> int:
        """Minutos del temporizador de apagado vigentes (0 = desactivado)."""
        try:
            return int(getattr(self, "_sleep_minutes", 0) or 0)
        except Exception:  # noqa: BLE001 - ilegible = desactivado
            return 0

    def set_sleep_timer(self, minutes: int) -> None:
        """Arma/cancela el temporizador: al vencer pausa la reproducción."""
        try:
            mins = int(minutes)
        except (TypeError, ValueError):
            return
        if mins not in (0, 15, 30, 60):
            return
        try:
            self._sleep_minutes = mins
            timer = self._sleep_timer_obj()
            if mins <= 0:
                timer.stop()
                self._set_status_message("")
            else:
                timer.start(mins * 60 * 1000)
                self._set_status_message(f"Temporizador: pausa en {mins} min")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el menú no rompe
            logger.debug("ui/player_tracks.py:set_sleep_timer fallo ignorado: %r", exc)

    def _on_sleep_timer_timeout(self) -> None:
        """Al vencer: pausa si suena y avisa. Nunca lanza."""
        try:
            self._sleep_minutes = 0
            self._set_status_message("Temporizador: reproducción pausada")
            player = getattr(self, "_player", None)
            playing = False
            try:
                if player is not None and HAS_MULTIMEDIA:
                    from PySide6.QtMultimedia import QMediaPlayer as _P

                    playing = player.playbackState() == _P.PlaybackState.PlayingState
            except Exception:  # noqa: BLE001 - estado ilegible = no pausar a ciegas
                playing = False
            if playing:
                toggler = getattr(self, "toggle_play", None)
                if callable(toggler):
                    toggler()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: el timer no rompe
            logger.debug("ui/player_tracks.py:_on_sleep_timer_timeout fallo ignorado: %r", exc)

    def set_library_folders(self, movies_folder: object = "", series_folder: object = "") -> None:
        """Carpetas de biblioteca (deciden el botón «mover»). Nunca lanza."""
        try:
            self._library_movies_folder = str(movies_folder or "")
            self._library_series_folder = str(series_folder or "")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin carpetas
            logger.debug("ui/player_tracks.py:set_library_folders fallo ignorado: %r", exc)
            return
        try:
            self._refresh_move_library_button()
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug("ui/player_tracks.py:set_library_folders refresco fallo ignorado: %r", exc)

    def _refresh_move_library_button(self) -> None:
        """Muestra «mover» con cualquier vídeo en curso (el diálogo decide destino).

        No depende de si el archivo está dentro de la biblioteca: el
        usuario puede querer moverlo a Películas o a Series aunque ya
        esté en una carpeta configurada (p. ej. abierto con el tipo
        equivocado). Música no muestra el botón.
        """
        try:
            visible = False
            try:
                item = self._item if isinstance(getattr(self, "_item", None), dict) else {}
                kind = str(item.get("kind") or "")
                path = str(item.get("path") or "")
                visible = bool(path and kind != "music" and is_supported_video_path(path))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: botón oculto
                logger.debug(
                    "ui/player_tracks.py:_refresh_move_library_button fallo ignorado: %r", exc
                )
                visible = False
            for btn in (
                getattr(self, "btn_move_library", None),
                getattr(getattr(self, "_fs_overlay", None), "btn_move_library", None),
            ):
                if btn is None:
                    continue
                try:
                    btn.setVisible(bool(visible))
                    if visible:
                        btn.setToolTip("Mover a la biblioteca (elegir Películas o Series)")
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_tracks.py:_refresh_move_library_button botón fallo ignorado: %r",
                        exc,
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: botón oculto
            logger.debug("ui/player_tracks.py:_refresh_move_library_button fallo ignorado: %r", exc)

    def retarget_item_path(self, new_path: object, meta: dict[str, Any] | None = None) -> None:
        """Apunta el item en curso a la nueva ruta y metadatos (tras moverlo).

        La reproducción en curso no se reinicia: el backend ya tiene el
        fichero abierto; solo cambian los guardados, títulos y el tipo
        siguientes. Nunca lanza.
        """
        try:
            target = str(new_path or "")
            if target and isinstance(getattr(self, "_item", None), dict):
                self._item["path"] = target
                if isinstance(meta, dict):
                    category = str(meta.get("category") or "")
                    if category == "series":
                        show = str(
                            meta.get("show") or meta.get("title") or self._item.get("title") or ""
                        ).strip()
                        self._item["kind"] = "series"
                        self._item["title"] = show
                        self._item["show"] = show
                        try:
                            from core.media_manager import show_key

                            self._item["show_key"] = show_key(show)
                        except Exception as exc:  # noqa: BLE001 - show_key opcional
                            logger.debug(
                                "ui/player_tracks.py:retarget_item_path show_key ignorado: %r",
                                exc,
                            )
                        try:
                            self._item["season"] = max(1, int(meta.get("season") or 1))
                        except (TypeError, ValueError):
                            self._item["season"] = 1
                        episode = meta.get("episode")
                        if episode is not None:
                            self._item["episode"] = episode
                        else:
                            self._item.pop("episode", None)
                        self._item["episode_title"] = str(meta.get("episode_title") or "")
                        episode_label = str(meta.get("episode_label") or "")
                        self._item["episode_label"] = episode_label
                        self._item["subtitle"] = episode_label
                    elif category == "movie":
                        title = str(
                            meta.get("movie_title")
                            or meta.get("title")
                            or self._item.get("title")
                            or ""
                        )
                        self._item["kind"] = "movie"
                        self._item["title"] = title
                        for key in (
                            "show",
                            "show_key",
                            "season",
                            "episode",
                            "episode_title",
                            "episode_label",
                            "subtitle",
                        ):
                            self._item.pop(key, None)
                refresh_titles = getattr(self, "_refresh_titles_for_item", None)
                if callable(refresh_titles):
                    try:
                        refresh_titles()
                    except Exception as exc:  # noqa: BLE001 - cosmético
                        logger.debug(
                            "ui/player_tracks.py:retarget_item_path títulos fallo ignorado: %r", exc
                        )
                try:
                    self._refresh_move_library_button()
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_tracks.py:retarget_item_path refresco fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin retarget
            logger.debug("ui/player_tracks.py:retarget_item_path fallo ignorado: %r", exc)

    def set_audio_output(self, pref: Any) -> None:
        """Aplica la preferencia de salida sin emitir ni persistir.

        ``"default"`` (o valor vacío/inválido) = predeterminada del
        sistema. OcioTab la llama al abrir con el valor de
        ``media.audio_output``; el guardado solo ocurre ante elección
        explícita del usuario (ver ``_select_audio_output_device``).
        Nunca lanza.
        """
        try:
            from core.config import sanitize_audio_output

            pref = sanitize_audio_output(pref)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:set_audio_output fallo ignorado: %r", exc)
            try:
                pref = str(pref).strip() or AUDIO_OUTPUT_DEFAULT
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:set_audio_output fallo ignorado: %r", exc)
                pref = AUDIO_OUTPUT_DEFAULT
        self._audio_output_pref = pref
        try:
            self._apply_audio_output_pref()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:set_audio_output fallo ignorado: %r", exc)

    def audio_output_devices(self) -> list:
        """Dispositivos de salida no nulos (nunca lanza)."""
        try:
            if not HAS_MULTIMEDIA:
                return []
            from PySide6.QtMultimedia import QMediaDevices

            devs = QMediaDevices.audioOutputs()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:audio_output_devices fallo ignorado: %r", exc)
            return []
        try:
            return [d for d in (devs or []) if not d.isNull()]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:audio_output_devices fallo ignorado: %r", exc)
            return []

    def current_audio_output_label(self) -> str:
        """Etiqueta de la salida efectiva (para tooltips). Nunca lanza."""
        try:
            if not HAS_MULTIMEDIA or self._audio is None:
                return "No disponible"
            label = audio_device_label(self._audio.device())
            if not label:
                return "No disponible"
            if self._audio_output_pref == AUDIO_OUTPUT_DEFAULT:
                return f"{label} (sistema)"
            return label
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:current_audio_output_label fallo ignorado: %r", exc)
            return "—"

    def _apply_audio_output_pref(self) -> None:
        """Conmuta QAudioOutput a la preferencia (o al sistema).

        Si el dispositivo elegido ya no existe (desconectado), cae a la
        predeterminada del sistema sin tocar la preferencia: al
        reconectarlo, el siguiente ``audioOutputsChanged`` la restaura.
        Conserva volumen y mute. Nunca lanza ni detiene la reproducción.
        """
        if not HAS_MULTIMEDIA or self._audio is None:
            return
        try:
            from PySide6.QtMultimedia import QMediaDevices

            target = None
            if self._audio_output_pref != AUDIO_OUTPUT_DEFAULT:
                for dev in self.audio_output_devices():
                    if audio_device_id_str(dev) == self._audio_output_pref:
                        target = dev
                        break
            if target is None:
                target = QMediaDevices.defaultAudioOutput()
            if target is None or target.isNull():
                return
            try:
                current_id = audio_device_id_str(self._audio.device())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc)
                current_id = ""
            if current_id != audio_device_id_str(target):
                try:
                    volume = float(self._audio.volume())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc
                    )
                    volume = 0.7
                try:
                    muted = bool(self._audio.isMuted())
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc
                    )
                    muted = False
                try:
                    self._audio.setDevice(target)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc
                    )
                    return
                try:
                    self._audio.setVolume(volume)
                    self._audio.setMuted(muted)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc
                    )
                try:
                    _sched = getattr(self, "_schedule_stream_gain", None)
                    if callable(_sched):
                        _sched()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_apply_audio_output_pref ganancia fallo ignorado: %r",
                        exc,
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc)
        finally:
            try:
                self._refresh_output_button()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_apply_audio_output_pref fallo ignorado: %r", exc)

    def _on_audio_outputs_changed(self) -> None:
        """Dispositivos enchufados/desconectados o cambio del sistema.

        En modo ``"default"`` sigue a la nueva predeterminada; con un
        dispositivo fijo, restaura la preferencia si volvió o cae al
        sistema si desapareció. Nunca lanza ni interrumpe la escucha.
        """
        try:
            self._apply_audio_output_pref()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_on_audio_outputs_changed fallo ignorado: %r", exc)

    def _select_audio_output_device(self, pref: str) -> None:
        """Elección explícita del usuario: aplica, avisa y persiste (vía Ocio)."""
        try:
            from core.config import sanitize_audio_output

            pref = sanitize_audio_output(pref)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_output_device fallo ignorado: %r", exc)
            try:
                pref = str(pref).strip() or AUDIO_OUTPUT_DEFAULT
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/player_tracks.py:_select_audio_output_device fallo ignorado: %r", exc
                )
                pref = AUDIO_OUTPUT_DEFAULT
        self._audio_output_pref = pref
        try:
            self._apply_audio_output_pref()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_output_device fallo ignorado: %r", exc)
        try:
            self.audio_output_changed.emit(pref)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_select_audio_output_device fallo ignorado: %r", exc)

    def _refresh_output_button(self, *, active_audio_label: str | None = None) -> None:
        """Tooltip del botón de audio (pista + salida efectivas). Solo visual.

        ``active_audio_label`` permite refrescar justo tras una
        selección manual, antes de que el backend confirme el activo.
        """
        try:
            btn = getattr(self, "btn_output", None)
            if btn is None:
                return
            btn.setToolTip(self._audio_button_tooltip(active_audio_label))
            btn.setAccessibleName("Audio: pista y dispositivo de salida")
            if getattr(self, "_fs_overlay", None) is not None:
                try:
                    anchor = getattr(self._fs_overlay, "btn_output", None)
                    if anchor is not None:
                        anchor.setToolTip(self._audio_button_tooltip(active_audio_label))
                        anchor.setAccessibleName("Audio: pista y dispositivo de salida")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_refresh_output_button fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_refresh_output_button fallo ignorado: %r", exc)

    def _active_audio_label(self) -> str:
        """Etiqueta de la pista de audio activa (``""`` si no hay)."""
        try:
            audio_entries, _subs, active_audio, _active_subs = self._current_track_data()
            if active_audio is None:
                return ""
            for track_index, label in audio_entries:
                if int(track_index) == int(active_audio):
                    return str(label)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_active_audio_label fallo ignorado: %r", exc)
        return ""

    def _audio_button_tooltip(self, active_audio_label: str | None = None) -> str:
        """Tooltip del botón de audio: pista y salida efectivas."""
        salida = self.current_audio_output_label()
        pista = ""
        try:
            if isinstance(active_audio_label, str):
                pista = active_audio_label.strip()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_audio_button_tooltip fallo ignorado: %r", exc)
        if not pista:
            pista = self._active_audio_label()
        if pista:
            return (
                f"Audio: pista {pista} · salida {salida}\n"
                "Clic para cambiar la pista o el dispositivo de salida"
            )
        return f"Audio: salida {salida}\nClic para cambiar la pista o el dispositivo de salida"

    def _fill_audio_track_menu(
        self,
        menu: QMenu,
        entries: list[tuple[int, str]] | None,
        active_audio: int | None,
    ) -> None:
        """Rellena ``menu`` con las pistas de audio (grupo exclusivo).

        Compartido por el menú de pistas y por el menú del botón de
        audio. Sin selección backend: ninguna marcada. Nunca lanza.
        """
        try:
            group = QActionGroup(menu)
            group.setExclusive(True)
            for track_index, label in entries or []:
                act = QAction(str(label), menu)
                act.setCheckable(True)
                try:
                    act.setChecked(
                        active_audio is not None and int(track_index) == int(active_audio)
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/player_tracks.py:_fill_audio_track_menu fallo ignorado: %r", exc
                    )
                    act.setChecked(False)
                act.triggered.connect(
                    lambda _checked=False, i=int(track_index): self._select_audio_track(i)
                )
                group.addAction(act)
                menu.addAction(act)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_fill_audio_track_menu fallo ignorado: %r", exc)

    def _fill_output_menu(self, menu: QMenu) -> None:
        """Rellena ``menu`` con predeterminada + dispositivos (exclusivo).

        Usado por el botón dedicado y por el submenú del menú de pistas.
        Nunca inventa dispositivos: solo ``QMediaDevices``. Nunca lanza.
        """
        try:
            from PySide6.QtGui import QAction, QActionGroup
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_fill_output_menu fallo ignorado: %r", exc)
            return
        try:
            group = QActionGroup(menu)
            group.setExclusive(True)
            try:
                from PySide6.QtMultimedia import QMediaDevices

                system_label = audio_device_label(QMediaDevices.defaultAudioOutput())
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_fill_output_menu fallo ignorado: %r", exc)
                system_label = ""
            default_text = "Predeterminado del sistema"
            if system_label:
                default_text += f" ({system_label})"
            default_act = QAction(default_text, menu)
            default_act.setCheckable(True)
            try:
                default_act.setChecked(self._audio_output_pref == AUDIO_OUTPUT_DEFAULT)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_fill_output_menu fallo ignorado: %r", exc)
            default_act.triggered.connect(
                lambda _checked=False: self._select_audio_output_device(AUDIO_OUTPUT_DEFAULT)
            )
            group.addAction(default_act)
            menu.addAction(default_act)
            devices = self.audio_output_devices()
            if devices:
                try:
                    menu.addSeparator()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_tracks.py:_fill_output_menu fallo ignorado: %r", exc)
                for dev in devices:
                    dev_id = audio_device_id_str(dev)
                    label = audio_device_label(dev) or dev_id or "Dispositivo"
                    act = QAction(str(label), menu)
                    act.setCheckable(True)
                    try:
                        act.setChecked(
                            self._audio_output_pref != AUDIO_OUTPUT_DEFAULT
                            and dev_id == self._audio_output_pref
                        )
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_tracks.py:_fill_output_menu fallo ignorado: %r", exc
                        )
                        act.setChecked(False)
                    act.triggered.connect(
                        lambda _checked=False, i=str(dev_id): self._select_audio_output_device(i)
                    )
                    group.addAction(act)
                    menu.addAction(act)
            else:
                empty = QAction("No hay salidas de audio disponibles", menu)
                empty.setEnabled(False)
                menu.addAction(empty)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_fill_output_menu fallo ignorado: %r", exc)

    def _build_output_menu(self) -> QMenu:
        """Menú de salida de audio (fresco en cada apertura). Nunca lanza."""
        menu = QMenu(self._qwidget())
        try:
            menu.setStyleSheet(self._track_menu_style())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_output_menu fallo ignorado: %r", exc)
        try:
            self._fill_output_menu(menu)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_output_menu fallo ignorado: %r", exc)
        return menu

    def _build_audio_settings_menu(self) -> QMenu:
        """Menú del botón de audio: pista (si hay >1) + dispositivo.

        La sección de pista solo aparece con varias pistas (con una no
        hay nada que elegir); la de dispositivo, siempre. Fresco en
        cada apertura, vía los mismos helpers que el menú de pistas.
        Nunca lanza.
        """
        menu = QMenu(self._qwidget())
        try:
            menu.setStyleSheet(self._track_menu_style())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_audio_settings_menu fallo ignorado: %r", exc)
        try:
            audio_entries, _subs, active_audio, _active_subs = self._current_track_data()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_audio_settings_menu fallo ignorado: %r", exc)
            audio_entries, active_audio = [], None
        if len(audio_entries or []) > 1:
            try:
                track_menu = menu.addMenu("Pista de audio")
                self._fill_audio_track_menu(track_menu, audio_entries, active_audio)
                menu.addSeparator()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/player_tracks.py:_build_audio_settings_menu fallo ignorado: %r", exc
                )
        try:
            output_menu = menu.addMenu("Dispositivo de salida")
            self._fill_output_menu(output_menu)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_audio_settings_menu fallo ignorado: %r", exc)
        return menu

    def _show_audio_settings_menu_from_button(self, button=None) -> None:
        """Abre el menú de audio anclado al botón dedicado (de la barra emisora)."""
        try:
            menu = self._build_audio_settings_menu()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/player_tracks.py:_show_audio_settings_menu_from_button fallo ignorado: %r", exc
            )
            return
        try:
            anchor = button if button is not None else self.btn_output
            pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
            menu.exec(pos)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/player_tracks.py:_show_audio_settings_menu_from_button fallo ignorado: %r", exc
            )
        finally:
            try:
                menu.deleteLater()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug(
                    "ui/player_tracks.py:_show_audio_settings_menu_from_button fallo ignorado: %r",
                    exc,
                )

    def _show_output_menu_from_button(self, button=None) -> None:
        """Compat: abre el menú de audio anclado al botón dedicado."""
        self._show_audio_settings_menu_from_button(button)

    def _show_output_menu_fs(self) -> None:
        """Compat: abre el menú de audio anclado al botón del overlay (FS)."""
        try:
            menu = self._build_audio_settings_menu()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_output_menu_fs fallo ignorado: %r", exc)
            return
        try:
            anchor = getattr(getattr(self, "_fs_overlay", None), "btn_output", None)
            if anchor is not None:
                pos = anchor.mapToGlobal(anchor.rect().bottomLeft())
            else:
                from PySide6.QtGui import QCursor

                pos = QCursor.pos()
            menu.exec(pos)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_output_menu_fs fallo ignorado: %r", exc)
        finally:
            try:
                menu.deleteLater()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_show_output_menu_fs fallo ignorado: %r", exc)

    def _install_track_menu(self, widget: QWidget | None) -> None:
        """Activa el menú contextual de pistas UNA sola vez por widget."""
        if widget is None:
            return
        try:
            if bool(widget.property(self._TRACK_MENU_PROP)):
                return
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            widget.customContextMenuRequested.connect(self._show_track_menu)
            widget.setProperty(self._TRACK_MENU_PROP, True)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_install_track_menu fallo ignorado: %r", exc)

    def _track_menu_style(self) -> str:
        return (
            "QMenu {"
            f" background-color: {SURFACE}; color: {TEXT};"
            f" border: 1px solid {BORDER}; border-radius: 8px;"
            " padding: 4px; }"
            "QMenu::item { padding: 6px 22px 6px 28px; border-radius: 6px; }"
            "QMenu::item:selected {"
            f" background-color: {SURFACE_ALT}; color: {TEXT}; }}"
            "QMenu::item:disabled {"
            f" color: {TEXT_MUTED}; background: transparent; }}"
            "QMenu::indicator { width: 14px; height: 14px; }"
            "QMenu::separator { height: 1px;"
            f" background: {BORDER}; margin: 4px 8px; }}"
        )

    def _build_track_menu(self) -> QMenu:
        """Construye el menú contextual con las pistas reales actuales.

        Se crea fresco en cada apertura (sin conexiones colgando): el
        llamante lo muestra con ``exec()`` y lo destruye después. Nunca
        inventa pistas: solo ``audioTracks()/subtitleTracks()`` y sus
        activos. Nunca toca reproducción, progreso ni historial.
        """
        menu = QMenu(self._qwidget())
        try:
            menu.setStyleSheet(self._track_menu_style())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
        try:
            audio_entries, subs_entries, active_audio, active_subs = self._current_track_data()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
            audio_entries, subs_entries, active_audio, active_subs = [], [], None, None
        # --- Salida de audio: auriculares / monitor / sistema. ---
        try:
            output_menu = menu.addMenu("Salida de audio")
            self._fill_output_menu(output_menu)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
        # --- Audio: visible siempre; deshabilitado si no hay pistas. ---
        audio_menu = menu.addMenu("Audio")
        try:
            if not audio_entries:
                audio_menu.setEnabled(False)
            else:
                self._fill_audio_track_menu(audio_menu, audio_entries, active_audio)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
        # --- Subtítulos: siempre al menos «Desactivados». ---
        subs_menu = menu.addMenu("Subtítulos")
        try:
            subs_group = QActionGroup(menu)
            subs_group.setExclusive(True)
            off = QAction(self.OFF_TEXT, menu)
            off.setCheckable(True)
            off.setChecked(active_subs is None)
            off.triggered.connect(lambda _checked=False: self._select_subtitle_track(-1))
            subs_group.addAction(off)
            subs_menu.addAction(off)
            if subs_entries:
                try:
                    subs_menu.addSeparator()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
                for track_index, label in subs_entries:
                    act = QAction(str(label), menu)
                    act.setCheckable(True)
                    try:
                        act.setChecked(
                            active_subs is not None and int(track_index) == int(active_subs)
                        )
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc
                        )
                        act.setChecked(False)
                    act.triggered.connect(
                        lambda _checked=False, i=int(track_index): self._select_subtitle_track(i)
                    )
                    subs_group.addAction(act)
                    subs_menu.addAction(act)
            # Subtitulo lateral (.srt/.ass/...) junto al video: el
            # backend no lo expone como pista y Qt Multimedia no
            # permite cargarlo; se avisa en vez de parecer que no hay.
            try:
                _item = self._item if isinstance(self._item, dict) else {}
                _sidecar = find_sidecar_subtitle(str(_item.get("path") or "")) if _item else None
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin aviso si falla
                logger.debug(
                    "ui/player_tracks.py:_build_track_menu lateral fallo ignorado: %r", exc
                )
                _sidecar = None
            if _sidecar:
                _name = str(_sidecar).replace("\\", "/").rsplit("/", 1)[-1]
                try:
                    subs_menu.addSeparator()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
                _act = QAction(f"Externo junto al archivo (no cargado): {_name}", menu)
                _act.setEnabled(False)
                subs_menu.addAction(_act)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_build_track_menu fallo ignorado: %r", exc)
        # --- Capítulos / siguiente de carpeta / temporizador (Fase 3). ---
        try:
            chapters = self._chapter_starts()
            if chapters:
                menu.addSeparator()
                act_prev = QAction("Capítulo anterior", menu)
                act_prev.setEnabled(self._chapter_target(-1) is not None)
                act_prev.triggered.connect(lambda _c=False: self._select_chapter_delta(-1))
                menu.addAction(act_prev)
                act_next = QAction("Capítulo siguiente", menu)
                act_next.setEnabled(self._chapter_target(1) is not None)
                act_next.triggered.connect(lambda _c=False: self._select_chapter_delta(1))
                menu.addAction(act_next)
            next_path = self._folder_next_path()
            if next_path:
                menu.addSeparator()
                _next_name = str(next_path).replace("\\", "/").rsplit("/", 1)[-1]
                act_folder = QAction(f"Siguiente de la carpeta: {_next_name}", menu)
                act_folder.triggered.connect(lambda _c=False: self._open_folder_next())
                menu.addAction(act_folder)
            menu.addSeparator()
            sleep_menu = menu.addMenu("Temporizador de apagado")
            sleep_group = QActionGroup(sleep_menu)
            sleep_group.setExclusive(True)
            current_mins = self.sleep_timer_minutes()
            for label, mins in (("Desactivado", 0), ("15 min", 15), ("30 min", 30), ("60 min", 60)):
                act = QAction(label, sleep_menu)
                act.setCheckable(True)
                act.setChecked(int(mins) == int(current_mins))
                act.triggered.connect(lambda _c=False, m=int(mins): self.set_sleep_timer(m))
                sleep_group.addAction(act)
                sleep_menu.addAction(act)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: menú sin extras
            logger.debug("ui/player_tracks.py:_build_track_menu extras fallo ignorado: %r", exc)
        return menu

    def _show_track_menu(self, pos) -> None:
        """Slot de ``customContextMenuRequested``: abre el menú de pistas."""
        source: QWidget | None = None
        try:
            sender = self.sender()
            if isinstance(sender, QWidget):
                source = sender
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_track_menu fallo ignorado: %r", exc)
            source = None
        if source is None:
            source = getattr(self, "video_container", None) or self._qwidget()
        try:
            menu = self._build_track_menu()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_track_menu fallo ignorado: %r", exc)
            return
        try:
            try:
                global_pos = source.mapToGlobal(pos)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_show_track_menu fallo ignorado: %r", exc)
                try:
                    from PySide6.QtGui import QCursor

                    global_pos = QCursor.pos()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/player_tracks.py:_show_track_menu fallo ignorado: %r", exc)
                    menu.deleteLater()
                    return
            menu.exec(global_pos)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/player_tracks.py:_show_track_menu fallo ignorado: %r", exc)
        finally:
            try:
                menu.deleteLater()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/player_tracks.py:_show_track_menu fallo ignorado: %r", exc)
