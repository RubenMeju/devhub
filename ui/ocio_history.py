"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

from ui.ocio_host import OcioHostAttrs

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QMessageBox,
)

from core import media_manager as _media_manager_module
from core.history_progress import (
    build_history_entries,
    find_next_episode,
    movie_progress,
    next_label,
    parse_history_episode,
    series_line,
    series_tracking,
)
from core.media_manager import (
    show_key,
)
from ui.history_card import format_history_date
from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    )


import logging

logger = logging.getLogger("ui.ocio_tab")

class OcioHistoryMixin(OcioHostAttrs):
    def _watched_paths(self, limit: int = 5000) -> set[str]:
        # S1: solo rutas -> camino barato sin overlay TMDB ni ids.
        try:
            history_paths = getattr(self._media_manager, "history_paths", None)
            if callable(history_paths):
                return history_paths(limit=limit)
            return {str(r.get("path") or "") for r in self._media_manager.get_history(limit=limit)}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_watched_paths fallo ignorado: %r", exc)
            return set()

    def _first_unwatched_episode(self, show: dict[str, Any]) -> dict[str, Any] | None:
        # "Continuar" desde Inicio debe reanudar el episodio a medias
        # (p. ej. S07E24) antes que el primer episodio nunca abierto
        # (p. ej. S01E07). El episodio en curso ya está en el historial
        # y la lógica anterior lo saltaba siempre.
        seasons: dict[int, list[dict[str, Any]]] = show.get("seasons") or {}
        ordered: list[dict[str, Any]] = []
        for season in sorted(seasons):
            ordered.extend(seasons[season])
        try:
            from core.history_progress import select_resume_episode

            return select_resume_episode(ordered, self._watched_paths())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_first_unwatched_episode fallo ignorado: %r", exc)
        watched = self._watched_paths()
        for ep in ordered:
            if str(ep.get("path") or "") not in watched:
                return ep
        return ordered[0] if ordered else None

    def _history_record_for(
        self, path: str, *, flush: bool = True
    ) -> dict[str, Any] | None:
        """Registro previo del historial para ``path`` (o ``None``).

        Fase 1: lectura directa sin overlay TMDB ni ordenación (el
        resume solo necesita path/progreso/duración/marca restart);
        antes se leía el historial completo dos veces por apertura.
        S2: flush previo — un guardado encolado aún sin aplicar no
        debe dejar el resume obsoleto (flush sin pendientes = no-op).
        ``flush=False`` (avance musical EOF, gapless): lee lo ya
        aplicado sin esperar a la cola; el guardado del tema anterior
        sigue en el worker y aterriza instantes después.
        """
        if not path:
            return None
        if flush:
            self._flush_pending_saves()
        try:
            records = None
            reader = getattr(self._media_manager, "_history_records", None)
            if callable(reader):
                records = reader()
            if records is None:
                records = self._media_manager.get_history(limit=5000)
            for record in records or []:
                if str(record.get("path") or "") == path:
                    return dict(record)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_history_record_for fallo ignorado: %r", exc)
            return None
        return None

    def _resume_position_ms(
        self, item: dict[str, Any], _record: Any = ...
    ) -> int | None:
        """Posición anterior guardada, o ``None`` para empezar de cero."""
        path = str(item.get("path") or "")
        if not path:
            return None
        # Música: por defecto siempre desde 0:00 (media.music_resume).
        # El progreso se sigue guardando (sesiones/estadísticas), pero
        # no se reanuda a mitad de canción como en una película.
        try:
            media_cfg = self.config.get("media") if isinstance(
                getattr(self, "config", None), dict) else None
            if str(item.get("kind") or "") == "music":
                from core.config import sanitize_music_resume

                raw_resume = media_cfg.get("music_resume") if isinstance(
                    media_cfg, dict) else None
                if not sanitize_music_resume(raw_resume):
                    return None
            else:
                # Vídeo (película/serie): reanuda salvo desactivación
                # expresa (media.video_resume, ON por defecto).
                from core.config import sanitize_video_resume

                raw_vresume = media_cfg.get("video_resume") if isinstance(
                    media_cfg, dict) else None
                if not sanitize_video_resume(raw_vresume):
                    return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_resume_position_ms fallo ignorado: %r", exc)
            return None
        # H6: tras Detener expreso, la siguiente vez empieza desde cero.
        try:
            if path in getattr(self, "_restart_paths", ()):
                return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_resume_position_ms fallo ignorado: %r", exc)
        record = self._history_record_for(path) if _record is ... else _record
        if record is None:
            return None
        # Fase 1: Detener expreso persistido en el propio historial
        # (sobrevive al reinicio de la app, no solo a la sesión).
        try:
            if record.get("restart"):
                return None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_resume_position_ms fallo ignorado: %r", exc)
        try:
            progress = int(record.get("progress_ms") or 0)
        except (TypeError, ValueError):
            return None
        if progress <= 0:
            return None
        try:
            duration = record.get("duration_ms")
            duration_n = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration_n = None
        # Umbral de «terminado» configurable (media.finished_threshold_percent,
        # 95 histórico): a partir de ahí se considera ya vista y se
        # reinicia desde el principio.
        threshold_pct = 95
        try:
            from core.config import sanitize_finished_threshold

            _media_cfg = self.config.get("media") if isinstance(
                getattr(self, "config", None), dict) else None
            threshold_pct = sanitize_finished_threshold(
                _media_cfg.get("finished_threshold_percent")
                if isinstance(_media_cfg, dict) else None)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback + log
            logger.debug(
                "ui/ocio_history.py:_resume_position_ms umbral ignorado: %r", exc)
            threshold_pct = 95
        if (duration_n and duration_n > 0
                and progress * 100 >= threshold_pct * duration_n):
            return None  # ya vista: reiniciar desde el principio
        return progress

    def _known_duration_ms(
        self, item: dict[str, Any], _record: Any = ...
    ) -> int | None:
        """Duración válida anterior (H1: no destruirla al reabrir)."""
        record = (
            self._history_record_for(str(item.get("path") or ""))
            if _record is ...
            else _record
        )
        if record is None:
            return None
        try:
            duration = record.get("duration_ms")
            duration_n = int(duration) if duration is not None else None
        except (TypeError, ValueError):
            return None
        return duration_n if duration_n and duration_n > 0 else None

    def _next_for_player(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """Siguiente episodio / canción para el reproductor."""
        if item.get("kind") == "music":
            try:
                if not getattr(self, "_music_queue_active", False):
                    return None
                queue = getattr(self, "_music_queue", None) or []
                if not queue:
                    return None
                # Sincronizar posición con el item actual (por si se abrió
                # directo sin pasar por _play_music_track). Solo None cae
                # al centinela: `pos or -1` convertiría el 0 legítimo.
                try:
                    _raw = getattr(self, "_music_queue_pos", -1)
                    pos = int(_raw) if _raw is not None else -1
                except (TypeError, ValueError):
                    pos = -1
                try:
                    cur = str(item.get("path") or "")
                    for i, t in enumerate(queue):
                        if isinstance(t, dict) and str(t.get("path") or "") == cur:
                            pos = i
                            self._music_queue_pos = i
                            break
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_history.py:_next_for_player fallo ignorado: %r", exc)

                def _with_poster(track: Any) -> dict[str, Any] | None:
                    if not isinstance(track, dict):
                        return None
                    out = dict(track)
                    if not out.get("poster") and out.get("cover"):
                        out["poster"] = out["cover"]
                    return out

                # Repeat-one: el "siguiente" es la misma canción (el
                # avance natural lo resuelve _on_music_track_finished).
                try:
                    repeat = self._music_repeat_mode()  # type: ignore[attr-defined]
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_history.py:_next_for_player fallo ignorado: %r", exc)
                    repeat = "off"
                if repeat == "one":
                    return _with_poster(item)
                # Orden efectivo (shuffle/repeat-all) si el mixin está;
                # respaldo secuencial histórico si falta.
                nxt_idx: int | None = None
                next_fn = getattr(self, "_music_next_index", None)
                if callable(next_fn):
                    try:
                        nxt_idx = next_fn(pos)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("ui/ocio_history.py:_next_for_player fallo ignorado: %r", exc)
                        nxt_idx = None
                if nxt_idx is None:
                    nxt_idx = pos + 1
                    if not (0 <= nxt_idx < len(queue)):
                        nxt_idx = None
                if nxt_idx is not None and 0 <= nxt_idx < len(queue):
                    return _with_poster(queue[nxt_idx])
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_next_for_player fallo ignorado: %r", exc)
            return None
        if item.get("kind") != "series":
            return None
        try:
            record = {
                "path": str(item.get("path") or ""),
                "title": str(item.get("title") or ""),
                "subtitle": str(item.get("episode_label") or item.get("subtitle") or ""),
            }
            nxt, _known = self._find_next_episode(record)
            if not nxt:
                return None
            out = dict(nxt)
            # Póster para la tarjeta del siguiente (Fase 4, solo lectura):
            # si el episodio no trae, resolver el de la serie.
            try:
                if not out.get("poster"):
                    poster = self._resolve_history_poster(
                        {"path": out.get("path") or record.get("path") or "",
                         "title": out.get("title") or record.get("title") or "",
                         "kind": "series"}
                    )
                    if poster:
                        out["poster"] = poster
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_next_for_player fallo ignorado: %r", exc)
            return out
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_next_for_player fallo ignorado: %r", exc)
            return None

    def _next_for_player_ex(
        self, item: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        """Proveedor único de «siguiente»: ``(item, fuente)``.

        ``fuente`` es ``"series"`` (tarjeta + cuenta atrás en el player),
        ``"music"`` (avance inmediato por cola en OcioTab) o ``""`` sin
        siguiente. El reproductor no deduce la política por ``kind``:
        la declara quien conoce la biblioteca y la cola.
        """
        try:
            nxt = self._next_for_player(item)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin siguiente
            logger.debug("ui/ocio_history.py:_next_for_player_ex fallo ignorado: %r", exc)
            return None, ""
        if not nxt:
            return None, ""
        src = str(item.get("kind") or "")
        return nxt, src if src in ("series", "music") else ""

    def _queue_mark_watched(self, **kwargs: Any) -> None:
        """Guardado de progreso en fondo (S2): encola en vez de escribir
        el JSON entero en el hilo GUI. Las lecturas críticas hacen
        flush antes (``_history_record_for`` / ``_load_history``)."""
        queue = getattr(self._media_manager, "queue_mark_watched", None)
        if callable(queue):
            queue(**kwargs)
        else:  # managers de test sin cola: comportamiento síncrono
            self._media_manager.mark_watched(**kwargs)

    def _flush_pending_saves(self) -> None:
        flush = getattr(self._media_manager, "flush_pending_saves", None)
        if callable(flush):
            try:
                # Espera acotada: esto corre en el hilo GUI antes de
                # lecturas de resume; 1 s basta (la aplicación normal
                # tarda ~decenas de ms) y evita congelar la ventana
                # con un disco lento/colgado. Managers sin el
                # parámetro conservan la llamada clásica.
                try:
                    flush(1.0)
                except TypeError:
                    flush()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_flush_pending_saves fallo ignorado: %r", exc)

    def _history_item_path(self, item: dict[str, Any]) -> str:
        try:
            return str((item or {}).get("path") or "")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_history_item_path fallo ignorado: %r", exc)
            return ""

    def _reload_history_views(self) -> None:
        """Recarga Últimos vistos + Home + marcas de series (best-effort)."""
        try:
            self._load_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_reload_history_views fallo ignorado: %r", exc)
        try:
            if self._active_series_dialog is not None:
                self._active_series_dialog.refresh_watched(
                    self._watched_paths()
                )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_reload_history_views fallo ignorado: %r", exc)

    def _snapshot_history_records(self, paths: Any) -> list[dict[str, Any]]:
        """Copia exacta de los registros para poder deshacer."""
        snapshot: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in paths or []:
            path = str(raw or "")
            if not path or path in seen:
                continue
            seen.add(path)
            record = None
            try:
                record = self._history_record_for(path)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_snapshot_history_records fallo ignorado: %r", exc)
                record = None
            if record is not None:
                snapshot.append(dict(record))
        return snapshot

    def _show_history_undo(self, records: list[dict[str, Any]], message: str) -> None:
        try:
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "history_page", None) if stack is not None else None
            if page is not None and hasattr(page, "show_undo"):
                page.show_undo([dict(r) for r in records], str(message))
                return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_show_history_undo fallo ignorado: %r", exc)
        try:
            self.show_toast(str(message))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_show_history_undo fallo ignorado: %r", exc)

    def _on_history_restart(self, item: dict[str, Any]) -> None:
        """«Reiniciar progreso»: borra el registro (con Deshacer).

        Acción explícita del usuario: la próxima reproducción de ese
        contenido empieza desde cero. Sin modal: la barra de
        Deshacer de la página permite recuperar el snapshot exacto.
        No toca ningún otro registro.
        """
        path = self._history_item_path(item)
        if not path:
            return
        snapshot = self._snapshot_history_records([path])
        try:
            removed = bool(self._media_manager.delete_history_entry(path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_on_history_restart fallo ignorado: %r", exc)
            return
        if removed:
            try:
                self._restart_paths.discard(path)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_on_history_restart fallo ignorado: %r", exc)
            self._reload_history_views()
            if snapshot:
                self._show_history_undo(snapshot, "Progreso reiniciado")

    def _on_history_delete(self, records: Any) -> None:
        """«Quitar del historial»: borra registros en lote (con Deshacer)."""
        try:
            items = [dict(r) for r in (records or []) if isinstance(r, dict)]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_on_history_delete fallo ignorado: %r", exc)
            return
        # Las tarjetas emiten registros o ítems con ``path``; forma
        # tolerante si llega un único dict.
        if isinstance(records, dict):
            items = [dict(records)]
        paths = [str(it.get("path") or "") for it in items if it.get("path")]
        if not paths:
            return
        snapshot = self._snapshot_history_records(paths)
        if not snapshot:
            snapshot = [dict(it) for it in items if it.get("path")]
        try:
            removed = int(self._media_manager.delete_history_entries(paths) or 0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            # Fallback por si un manager antiguo no tiene el lote.
            logger.debug("ui/ocio_history.py:_on_history_delete fallo ignorado: %r", exc)
            removed = 0
            for path in paths:
                try:
                    if self._media_manager.delete_history_entry(path):
                        removed += 1
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_history.py:_on_history_delete fallo ignorado: %r", exc)
                    continue
        if not removed:
            return
        for path in paths:
            try:
                self._restart_paths.discard(path)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_on_history_delete fallo ignorado: %r", exc)
        self._reload_history_views()
        message = (
            "Serie quitada del historial" if removed > 1 else "Quitado del historial"
        )
        if snapshot:
            self._show_history_undo(snapshot, message)

    def _on_history_restore(self, records: Any) -> None:
        """Deshacer: restaura el snapshot conservando fecha/progreso."""
        try:
            items = [dict(r) for r in (records or []) if isinstance(r, dict) and r.get("path")]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_on_history_restore fallo ignorado: %r", exc)
            return
        if not items:
            return
        try:
            self._media_manager.restore_history_entries(items)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_on_history_restore fallo ignorado: %r", exc)
            return
        for it in items:
            try:
                self._restart_paths.discard(str(it.get("path") or ""))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_on_history_restore fallo ignorado: %r", exc)
        self._reload_history_views()

    def _on_history_mark_seen(self, item: dict[str, Any]) -> None:
        """«Marcar como visto»: fija el progreso a la duración conocida.

        Solo cuando el historial conserva una duración válida (> 0);
        sin duración conocida no se inventa ningún «visto» y se informa.
        """
        path = self._history_item_path(item)
        if not path:
            return
        record = self._history_record_for(path)
        duration: int | None = None
        if record is not None:
            try:
                raw = record.get("duration_ms")
                duration = int(raw) if raw is not None else None
            except (TypeError, ValueError):
                duration = None
        if duration is None or duration <= 0:
            try:
                QMessageBox.information(
                    self._qwidget(),
                    "Marcar como visto",
                    "Este contenido no tiene una duración conocida, "
                    "así que no se puede marcar como visto sin inventar datos.",
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_on_history_mark_seen fallo ignorado: %r", exc)
            return
        snapshot = [dict(record)] if record is not None else []
        try:
            self._media_manager.mark_watched(
                path=path,
                title=str((item or {}).get("title") or (record or {}).get("title") or ""),
                kind=str((item or {}).get("kind") or (record or {}).get("kind") or "movie"),
                progress_ms=int(duration),
                duration_ms=int(duration),
                year=(item or {}).get("year", (record or {}).get("year")),
                subtitle=(item or {}).get("episode_label")
                or (item or {}).get("subtitle")
                or (record or {}).get("subtitle"),
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_on_history_mark_seen fallo ignorado: %r", exc)
            return
        self._reload_history_views()
        if snapshot:
            self._show_history_undo(snapshot, "Marcado como visto")

    def _rebuild_history_library_index(self) -> None:
        """Index the scanned library by path and show for history enrichment."""
        by_path: dict[str, dict[str, Any]] = {}
        by_show: dict[str, list[dict[str, Any]]] = {}
        for ep in self._series_episodes or []:
            path = str(ep.get("path") or "")
            if path:
                by_path[path] = ep
            key = str(ep.get("show_key") or "")
            if key:
                by_show.setdefault(key, []).append(ep)
        for movie in getattr(self.movies_grid, "_all_items", []) or []:
            path = str(movie.get("path") or "")
            if path and path not in by_path:
                by_path[path] = movie
        # Descargadas: rellenan huecos (póster/next) sin desplazar a la
        # biblioteca: solo entran rutas y (show, temporada, episodio) nuevos.
        try:
            known_eps: set[tuple[str, Any, Any]] = {
                (
                    str(ep.get("show_key") or ""),
                    ep.get("season"),
                    ep.get("episode"),
                )
                for eps in by_show.values()
                for ep in eps
                if isinstance(ep, dict)
            }
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_rebuild_history_library_index fallo ignorado: %r", exc)
            known_eps = set()
        for item in getattr(self, "_downloads_items", None) or []:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "")
            if path and path not in by_path:
                by_path[path] = item
            if item.get("kind") == "series":
                try:
                    dkey = (
                        str(item.get("show_key") or ""),
                        item.get("season"),
                        item.get("episode"),
                    )
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_history.py:_rebuild_history_library_index fallo ignorado: %r", exc)
                    continue
                if dkey not in known_eps:
                    known_eps.add(dkey)
                    show_key = str(item.get("show_key") or "")
                    if show_key:
                        by_show.setdefault(show_key, []).append(item)
        self._history_lib_by_path = by_path
        self._history_lib_by_show = by_show

    def _resolve_history_poster(self, record: dict[str, Any]) -> str | None:
        """Resolve a history poster using only existing on-disk caches.

        Order: image next to the file (or its cached download) first,
        then the library/show poster already in memory, then the
        downloaded series poster. Read-only: never touches the network
        (no ``TMDBClient``/``PosterDownloader`` calls here).
        """
        path = str(record.get("path") or "")
        kind = record.get("kind", "movie")
        if path and path in self._history_poster_cache:
            return self._history_poster_cache[path]

        poster: str | None = None
        if path:
            try:
                if Path(path).is_file():
                    poster = _media_manager_module._find_poster(Path(path))  # noqa: SLF001 - reuse existing lookup
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_resolve_history_poster fallo ignorado: %r", exc)
                poster = None
        if poster is None:
            known = self._history_lib_by_path.get(path) if path else None
            if known and known.get("poster"):
                poster = str(known["poster"])
        if poster is None and kind == "series":
            title = str(record.get("title") or "")
            if title:
                try:
                    poster = _media_manager_module.downloaded_show_poster(show_key(title))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_history.py:_resolve_history_poster fallo ignorado: %r", exc)
                    poster = None
        if path:
            self._history_poster_cache[path] = poster
        return poster

    def _find_next_episode(self, record: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
        """Locate the real next episode for a series history record.

        Returns ``(next_episode_or_None, library_known)``. Matching is
        robust: by exact file path first, then by exact normalized show
        key plus (season, episode) — similar titles never get mixed.
        The next file must exist on disk, otherwise ``None`` is returned
        (no skipping to a later episode, nothing invented).
        """
        episodes = self._series_episodes or []
        if not episodes:
            return None, False

        rec_path = str(record.get("path") or "")
        candidates: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        library_known = False

        if rec_path and rec_path in self._history_lib_by_path:
            lib_ep = self._history_lib_by_path[rec_path]
            key = str(lib_ep.get("show_key") or "")
            if key and key in self._history_lib_by_show:
                candidates = self._history_lib_by_show[key]
                library_known = True
                current = {
                    "season": lib_ep.get("season"),
                    "episode": lib_ep.get("episode"),
                    "path": rec_path,
                }
        if not library_known:
            try:
                key = show_key(str(record.get("title") or ""))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_find_next_episode fallo ignorado: %r", exc)
                key = ""
            if key and key in self._history_lib_by_show:
                candidates = self._history_lib_by_show[key]
                library_known = True
                parsed = parse_history_episode(record)
                if parsed is not None:
                    current = {
                        "season": parsed["season"],
                        "episode": parsed["episode"],
                        "path": rec_path,
                    }

        if not library_known or current is None:
            return None, library_known
        nxt = find_next_episode(current, candidates)
        if nxt is None:
            return None, True
        nxt_path = str(nxt.get("path") or "")
        if not nxt_path or not Path(nxt_path).is_file():
            return None, True
        return nxt, True

    def _history_display(self, record: dict[str, Any]) -> dict[str, Any]:
        """Enrich a raw history record for :class:`HistoryCard` rendering."""
        kind = str(record.get("kind") or "movie")
        title = str(record.get("title") or "Sin título")
        try:
            _exists = bool(record.get("path")) and Path(str(record.get("path"))).is_file()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_history_display fallo ignorado: %r", exc)
            _exists = False
        display: dict[str, Any] = {
            "item": record,
            "title": title,
            "kind": kind,
            "year": record.get("year"),
            "date_text": format_history_date(record.get("watched_at")),
            "file_exists": _exists,
            "poster": self._resolve_history_poster(record),
            "progress": movie_progress(
                record.get("progress_ms"),
                record.get("duration_ms"),
                record.get("watched_at"),
            ),
            "series": None,
            "next_item": None,
        }
        if kind == "series":
            parsed = parse_history_episode(record)
            has_info = parsed is not None
            next_ep, library_known = self._find_next_episode(record)
            tracking = series_tracking(has_info, next_ep, library_known)
            info: dict[str, Any] = {"tracking": tracking, "has_info": has_info}
            if parsed is not None:
                info["season"] = parsed["season"]
                info["episode"] = parsed["episode"]
                info["episode_title"] = parsed.get("episode_title")
                info["line"] = series_line(parsed["season"], parsed["episode"])
            if next_ep is not None:
                try:
                    _season = next_ep.get("season")
                    _episode = next_ep.get("episode")
                    if _season is None or _episode is None:
                        raise TypeError("sin season/episode")
                    info["next_text"] = next_label(int(_season), int(_episode))
                except (TypeError, ValueError):
                    info["next_text"] = None
                display["next_item"] = next_ep
            display["series"] = info
        return display

    def _load_history(self) -> None:
        # Rediseño: se cargan las entradas conservadas (tope de disco
        # 5000, HISTORY_MAX_ENTRIES) y la vista pagina 50 a la vez; no
        # hay recorte configurable en Ajustes. Una sola renderización: la
        # página visible del stack; la lista legacy oculta solo se
        # alimenta si el stack no está listo (fallback pre-Fase 1).
        # S2: aplicar guardados encolados antes de leer (no-op si la
        # cola está vacía; durante la reproducción el llamante ya
        # retorna antes de llegar aquí vía la guarda de página).
        self._flush_pending_saves()
        try:
            history = self._media_manager.get_history(limit=5000)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_load_history fallo ignorado: %r", exc)
            history = []
        self._rebuild_history_library_index()
        displays = [self._history_display(record) for record in history]
        try:
            entries = build_history_entries(displays)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_load_history fallo ignorado: %r", exc)
            entries = []
        self._history_entries = entries
        rendered = False
        try:
            stack = getattr(self, "_home_stack", None)
            page = getattr(stack, "history_page", None) if stack is not None else None
            if page is not None:
                if hasattr(page, "set_entries"):
                    page.set_entries(entries)
                else:
                    page.set_items(displays)
                rendered = True
        except (RuntimeError, AttributeError):
            rendered = False
        if not rendered:
            try:
                self.history_list.set_items(displays)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_load_history fallo ignorado: %r", exc)
        # El Home ya no consume el historial (sin "Vistos recientemente"):
        # solo re-renderiza sus filas (biblioteca + Novedades).
        # Con vídeo abierto se omite ese re-render: es el tramo más caro
        # (reenumera la biblioteca y toca Novedades) y la página del
        # reproductor ni lo muestra. Al volver (_hide_player) se recarga
        # de todos modos porque ya estamos en la biblioteca.
        try:
            stack = getattr(self, "view_stack", None)
            page = getattr(self, "player_page", None)
            playing_page = (
                stack is not None
                and page is not None
                and stack.currentWidget() is page
                and getattr(self, "_player_item", None) is not None
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_load_history fallo ignorado: %r", exc)
            playing_page = False
        if playing_page:
            return
        try:
            self._refresh_home()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_load_history fallo ignorado: %r", exc)

    def _clear_history(self, scope: Any = "all") -> None:
        """Limpiar por ámbitos desde el menú ⋯ de Historial (con Deshacer).

        ``scope="seen"`` borra solo los registros en estado «vista»
        (>=95 % con duración real); cualquier otro valor borra todo.
        El botón legacy de la pestaña oculta pasa ``checked`` (bool)
        como argumento: se trata como «all», comportamiento anterior.
        """
        try:
            all_records = list(self._media_manager.get_history(limit=5000) or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_clear_history fallo ignorado: %r", exc)
            all_records = []
        if str(scope or "") == "seen":
            selected = [
                r
                for r in all_records
                if movie_progress(
                    r.get("progress_ms"), r.get("duration_ms"), r.get("watched_at")
                ).get("state")
                == "vista"
            ]
            title = "Limpiar vistos"
            noun = "entradas ya vistas"
        else:
            selected = list(all_records)
            title = "Limpiar historial"
            noun = "todo el historial de visionado"
        if not selected:
            try:
                self.show_toast("No hay nada que limpiar.")
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_clear_history fallo ignorado: %r", exc)
            return
        count = len(selected)
        try:
            answer = QMessageBox.question(
                self._qwidget(),
                title,
                f"¿Borrar {count} {'entrada' if count == 1 else 'entradas'} "
                f"({noun})?\nPodrás deshacerlo durante unos segundos.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        except (RuntimeError, AttributeError, TypeError):
            pass
        snapshot = [dict(r) for r in selected]
        paths = [str(r.get("path") or "") for r in selected if r.get("path")]
        try:
            if str(scope or "") == "seen":
                removed = int(self._media_manager.delete_history_entries(paths) or 0)
            else:
                removed = int(self._media_manager.clear_history() or 0)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_clear_history fallo ignorado: %r", exc)
            return
        if not removed:
            return
        for path in paths:
            try:
                self._restart_paths.discard(path)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_history.py:_clear_history fallo ignorado: %r", exc)
        self._load_history()
        try:
            self._refresh_home()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_history.py:_clear_history fallo ignorado: %r", exc)
        self._show_history_undo(snapshot, "Historial borrado")
