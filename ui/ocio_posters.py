"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

from ui.ocio_host import OcioHostAttrs

import os
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QMessageBox,
)

from core.media_manager import (
    build_series_groups,
)
from core.poster_downloader import PosterDownloaderThread
from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    _SinglePosterThread,
)


import logging

logger = logging.getLogger("ui.ocio_tab")


class OcioPostersMixin(OcioHostAttrs):
    def _invalidate_home_posters(self, paths: list[Any]) -> None:
        service = getattr(self, "_image_service", None)
        if service is None:
            return
        for path in paths or []:
            if not path or not isinstance(path, str):
                continue
            try:
                service.invalidate(path)
            except (RuntimeError, TypeError, ValueError, OSError, AttributeError):
                continue

    def _tmdb_status_message(self, status: str) -> str:
        if status == "missing":
            return "No hay clave TMDB en la bóveda."
        return "Bóveda bloqueada: desbloquéala para usar TMDB."

    def _on_redownload_poster(self, item: dict[str, Any]) -> None:
        """Re-descarga el póster de un único elemento desde la ficha de detalle.

        Asíncrono: la descarga (TMDB + escritura) corre en
        ``_SinglePosterThread`` con las mismas puertas que el lote; el
        resultado se aplica en el hilo GUI vía
        ``_on_redownload_finished``. Sin clave disponible no hay red
        ni escrituras. Una sola re-descarga a la vez.
        """
        tmdb, status = self._tmdb_context_or_none()
        if tmdb is None and status != "missing":
            QMessageBox.information(self._qwidget(), "Re-descargar póster", self._tmdb_status_message(status))
            return
        # Sin clave TMDB (bóveda desbloqueada) se usan fuentes públicas sin
        # clave; con bóveda bloqueada se mantiene la puerta de seguridad.

        existing = getattr(self, "_redownload_thread", None)
        try:
            already_running = existing is not None and existing.isRunning()
        except RuntimeError:
            already_running = False
        if already_running:
            QMessageBox.information(
                self._qwidget(),
                "Re-descargar póster",
                "Ya hay una re-descarga de póster en curso.",
            )
            return

        thread = _SinglePosterThread(
            item,
            tmdb.snapshot if tmdb is not None else None,
            tmdb.store if tmdb is not None else None,
            parent=self._qwidget(),
        )
        registry = getattr(self, "_worker_registry", None)
        if registry is not None:
            try:
                accepted = registry.track(thread)
            except RuntimeError:
                accepted = False
            if not accepted:
                QMessageBox.information(
                    self._qwidget(),
                    "Re-descargar póster",
                    "La aplicación se está cerrando: no se inicia la descarga.",
                )
                return
        self._redownload_thread = thread
        self._redownload_item = item
        # El item se captura en la conexión: aunque `finished` limpie
        # los atributos antes de entregar `finished_result`, el
        # resultado se aplica siempre al elemento correcto.
        thread.finished_result.connect(
            lambda result, _item=item: self._on_redownload_finished(result, _item)
        )
        thread.finished.connect(self._on_redownload_thread_finished)
        try:
            self._set_scan_spinning(True, tip="Descargando póster…")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_on_redownload_poster fallo ignorado: %r", exc)
        thread.start()

    def _on_redownload_finished(self, result: Any, item: dict[str, Any] | None = None) -> None:
        """Aplica el resultado de la re-descarga (hilo GUI)."""
        if item is None:
            item = getattr(self, "_redownload_item", None) or {}
        self._apply_redownload_result(
            item,
            result if isinstance(result, dict) else {"error": "Resultado no válido."},
        )

    def _on_redownload_thread_finished(self) -> None:
        self._redownload_thread = None
        self._redownload_item = None
        try:
            self._set_scan_spinning(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug(
                "ui/ocio_posters.py:_on_redownload_thread_finished fallo ignorado: %r", exc
            )

    def _apply_redownload_result(self, item: dict[str, Any], result: dict[str, Any]) -> None:
        """Efectos de UI de una re-descarga terminada (antes inline síncrono)."""
        if "seasons" in item:
            if result.get("error"):
                if result.get("stale"):
                    QMessageBox.information(self._qwidget(), "Re-descargar póster", str(result["error"]))
                else:
                    QMessageBox.warning(self._qwidget(), "Re-descargar póster", str(result["error"]))
                return
            if result.get("downloaded"):
                if isinstance(item, dict) and item.get("source") == "downloads":
                    # Show de Descargadas: el póster compartido vive en
                    # caché; propagarlo a los episodios planos y regenerar.
                    try:
                        from core.media_manager import downloaded_show_poster

                        poster = downloaded_show_poster(str(item.get("show_key") or ""))
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/ocio_posters.py:_apply_redownload_result fallo ignorado: %r", exc
                        )
                        poster = None
                    if poster:
                        try:
                            current = list(getattr(self, "_downloads_items", None) or [])
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug(
                                "ui/ocio_posters.py:_apply_redownload_result fallo ignorado: %r",
                                exc,
                            )
                            current = []
                        for ep in current:
                            try:
                                if (
                                    isinstance(ep, dict)
                                    and ep.get("kind") == "series"
                                    and str(ep.get("show_key") or "")
                                    == str(item.get("show_key") or "")
                                    and (
                                        not ep.get("poster")
                                        or not Path(str(ep["poster"])).is_file()
                                    )
                                ):
                                    ep["poster"] = poster
                            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                                logger.debug(
                                    "ui/ocio_posters.py:_apply_redownload_result fallo ignorado: %r",
                                    exc,
                                )
                                continue
                        self._downloads_items = current
                        item["poster"] = poster
                else:
                    self._refresh_series_grid()
                # Fase 1: invalidar la entrada y regenerar el Home.
                self._invalidate_home_posters([item.get("poster")])
                self._refresh_home()
                if self._active_series_dialog is not None:
                    try:
                        self._active_series_dialog.accept()
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/ocio_posters.py:_apply_redownload_result fallo ignorado: %r", exc
                        )
                    self._active_series_dialog = None
                QMessageBox.information(
                    self._qwidget(), "Re-descargar póster", "Póster actualizado correctamente."
                )
            return

        if result.get("error"):
            if result.get("stale"):
                QMessageBox.information(self._qwidget(), "Re-descargar póster", str(result["error"]))
            else:
                QMessageBox.warning(self._qwidget(), "Re-descargar póster", str(result["error"]))
            return
        if result.get("downloaded"):
            if isinstance(item, dict) and item.get("source") == "downloads":
                # No pertenece a la biblioteca: actualizar solo Descargadas.
                try:
                    current = list(getattr(self, "_downloads_items", None) or [])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_posters.py:_apply_redownload_result fallo ignorado: %r", exc
                    )
                    current = []
                replaced = False
                for i, existing in enumerate(current):
                    try:
                        if isinstance(existing, dict) and existing.get("id") == item.get("id"):
                            current[i] = item
                            replaced = True
                            break
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug(
                            "ui/ocio_posters.py:_apply_redownload_result fallo ignorado: %r", exc
                        )
                        continue
                if not replaced:
                    current.append(item)
                self._downloads_items = current
            else:
                # Refrescar la tarjeta en la cuadrícula correspondiente
                grid = self.movies_grid if item.get("kind") == "movie" else self.series_grid
                items = list(grid._all_items)
                for i, existing in enumerate(items):
                    if existing.get("id") == item.get("id"):
                        items[i] = item
                        break
                grid.set_items(items)
            # Fase 1: invalidar la entrada y regenerar el Home.
            self._invalidate_home_posters([item.get("poster")])
            self._refresh_home()
            QMessageBox.information(
                self._qwidget(), "Re-descargar póster", "Póster actualizado correctamente."
            )

    def _download_missing_posters(self) -> None:
        """Start downloading missing posters from TMDB, with user selection.

        Fase 2C: fuente única el store compartido. Sin contexto (bóveda
        bloqueada o sin clave) no hay hilo, ni red, ni escrituras, ni
        diálogos de clave. La antigua clave de ``config.json`` no se lee,
        no se pide y no se migra aquí (Fase 2E). Durante el drenaje de
        apagado (H-2C-03) no se inicia ningún worker: retorno silencioso.
        """
        from ui.poster_dialog import PosterDownloadDialog

        registry = getattr(self, "_worker_registry", None)
        if registry is not None and registry.is_draining:
            return

        tmdb, status = self._tmdb_context_or_none()
        if tmdb is None and status != "missing":
            QMessageBox.information(self._qwidget(), "Descarga de portadas", self._tmdb_status_message(status))
            return
        # Sin clave TMDB se descarga con fuentes públicas sin clave; la
        # bóveda bloqueada sigue sin lanzar red (puerta de seguridad).

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}

        # Determine scan target
        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")

        try:
            from core.config import sanitize_download_folders

            download_folders = sanitize_download_folders(media_config.get("download_folders", []))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_download_missing_posters fallo ignorado: %r", exc)
            download_folders = []

        if (
            not movies_folder
            and not series_folder
            and not download_folders
            and not media_config.get("music_folder")
            and not getattr(self, "_music_groups", None)
        ):
            return

        # Count current items in grids
        movies_count = len(self.movies_grid._all_items)
        series_count = len(self.series_grid._all_items)
        downloads_count = len(getattr(self, "_downloads_items", None) or [])
        # Música: álbumes sin portada (ni de carpeta, ni embebida, ni
        # ya descargada — el escáner ya aplica ese respaldo).
        music_missing = [
            g
            for g in (getattr(self, "_music_groups", None) or [])
            if isinstance(g, dict) and not g.get("cover")
        ]
        music_count = len(music_missing)

        dialog = PosterDownloadDialog(
            self._qwidget(),
            movies_count=movies_count,
            series_count=series_count,
            downloads_count=downloads_count,
            music_count=music_count,
            no_key=tmdb is None,
        )
        if not dialog.exec():
            return

        selections = dialog.selections()
        if (
            not selections["movies"]
            and not selections["series"]
            and not selections.get("downloads")
            and not selections.get("music")
        ):
            QMessageBox.warning(
                self._qwidget(),
                "Descarga de portadas",
                "Selecciona al menos una categoría (Películas, Series, Descargadas o Música).",
            )
            return

        folders: list[Path] = []
        kinds: list[str | None] = []
        exclude: list[bool] = []
        if selections["movies"] and movies_folder:
            folders.append(Path(movies_folder))
            kinds.append("movie")
            exclude.append(False)
        if selections["series"] and series_folder:
            folders.append(Path(series_folder))
            kinds.append("series")
            exclude.append(False)
        # Descargadas: autodetección peli/episodio (kind=None) y filtro
        # anti-juegos/samples (exclude=True).
        download_roots: list[str] = []
        if selections.get("downloads"):
            for folder in download_folders:
                try:
                    path = Path(str(folder)).expanduser()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_posters.py:_download_missing_posters fallo ignorado: %r", exc
                    )
                    continue
                folders.append(path)
                kinds.append(None)
                exclude.append(True)
                try:
                    download_roots.append(os.path.realpath(str(path)))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug(
                        "ui/ocio_posters.py:_download_missing_posters fallo ignorado: %r", exc
                    )
        self._poster_download_roots = download_roots
        self._poster_scopes = {
            "movies": bool(selections["movies"] and movies_folder),
            "series": bool(selections["series"] and series_folder),
            "downloads": bool(selections.get("downloads") and download_roots),
            "music": bool(selections.get("music")),
        }

        from core.config import MEDIA_POSTERS_DIR

        poster_dir = Path(MEDIA_POSTERS_DIR)

        # Música primero (iTunes, sin TMDB): si además hay lote TMDB,
        # queda pendiente y se lanza al terminar la música.
        if selections.get("music"):
            all_groups = [
                g for g in (getattr(self, "_music_groups", None) or []) if isinstance(g, dict)
            ]
            if selections.get("only_missing", True):
                music_albums = list(music_missing)
            else:
                # Re-descarga: álbumes sin portada local o cuya portada
                # actual ya es la descargada (las de carpeta ganan en
                # el escaneo y no merece la pena re-buscarlas).
                _pdir = str(poster_dir)
                music_albums = [
                    g
                    for g in all_groups
                    if not g.get("cover") or str(g.get("cover") or "").startswith(_pdir)
                ]
            started_music = self._start_music_cover_download(music_albums, poster_dir=poster_dir)
            if started_music:
                self._pending_poster_job = (
                    {
                        "folders": folders,
                        "kinds": kinds,
                        "exclude": exclude,
                        "tmdb": tmdb,
                        "poster_dir": poster_dir,
                    }
                    if folders
                    else None
                )
                return
            if not folders:
                return

        if not folders:
            return
        self._launch_poster_thread(folders, kinds, exclude, tmdb, poster_dir)

    def _launch_poster_thread(self, folders, kinds, exclude, tmdb, poster_dir) -> bool:
        """Lanza el lote de portadas (TMDB o fuentes públicas sin clave)."""
        self.btn_posters.setEnabled(False)
        self.btn_posters.setText("Descargando...")
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(True, tip="Descargando portadas…")

        # No duplicar workers: si ya hay uno en marcha se sale.
        old_poster = getattr(self, "_poster_thread", None)
        try:
            if old_poster is not None and old_poster.isRunning():
                return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_launch_poster_thread fallo ignorado: %r", exc)

        self._poster_thread = PosterDownloaderThread(
            self._media_manager,
            folders,
            snapshot=tmdb.snapshot if tmdb is not None else None,
            store=tmdb.store if tmdb is not None else None,
            poster_dir=poster_dir,
            timeout=15.0,
            kinds=kinds,
            exclude=exclude,
        )
        registry = getattr(self, "_worker_registry", None)
        if registry is not None:
            try:
                accepted = registry.track(self._poster_thread)
            except RuntimeError:
                accepted = False
            if not accepted:
                # Registro en drenaje (H-2C-03): no iniciar el hilo.
                # Se restaura la UI y la ficha sigue operativa en local.
                self._poster_thread = None
                self.btn_posters.setEnabled(True)
                self.btn_posters.setText("🖼️ Descargar portadas")
                self.progress_bar.setVisible(False)
                self._set_scan_spinning(False)
                return False
        self._poster_thread.progress.connect(self._on_poster_progress)
        self._poster_thread.completed.connect(self._on_poster_completed)
        self._poster_thread.start()
        return True

    def _start_music_cover_download(self, albums, poster_dir) -> bool:
        """Lanza el hilo de portadas de música. True si arrancó."""
        try:
            existing = getattr(self, "_music_cover_thread", None)
            if existing is not None and existing.isRunning():
                return False
            from core.music_cover_downloader import MusicCoverDownloaderThread

            thread = MusicCoverDownloaderThread(
                list(albums or []), poster_dir, timeout=15.0, parent=self
            )
            registry = getattr(self, "_worker_registry", None)
            if registry is not None:
                try:
                    accepted = registry.track(thread)
                except RuntimeError:
                    accepted = False
                if not accepted:
                    return False
            self._music_cover_thread = thread
            thread.progress.connect(self._on_poster_progress)
            thread.completed.connect(self._on_music_covers_completed)
            self.btn_posters.setEnabled(False)
            self.btn_posters.setText("Descargando portadas de música…")
            self.progress_bar.setVisible(False)
            self.progress_label.setText("")
            self._set_scan_spinning(True, tip="Descargando portadas de música…")
            thread.start()
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin lote de música
            logger.debug("ui/ocio_posters.py:_start_music_cover_download fallo ignorado: %r", exc)
            return False

    def _on_music_covers_completed(self, payload: object) -> None:
        """Fin del lote de música: refresca portadas y encadena TMDB."""
        self._music_cover_thread = None
        if self._is_closing():
            return
        data = payload if isinstance(payload, dict) else {}
        downloaded = list(data.get("downloaded") or [])
        already = list(data.get("already_had") or [])
        errors = list(data.get("errors") or [])
        self._music_cover_summary = {
            "downloaded": len(downloaded),
            "already": len(already),
            "errors": len(errors),
        }
        # Re-agrupar con las portadas nuevas (el escáner las aplica
        # como respaldo) sin re-escanear el disco. La construcción
        # corre en fondo (F3); al terminar se reasignan los modelos
        # conservando las playlists ya publicadas.
        try:
            tracks = list(getattr(self, "_music_items", None) or [])
            if tracks:
                folder = str(getattr(self, "_scan_current_music_folder", "") or "")
                self._start_music_build(tracks, folder, mode="covers", load_playlists=False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: se conserva lo anterior
            logger.debug("ui/ocio_posters.py:_on_music_covers_completed fallo ignorado: %r", exc)

        pending = getattr(self, "_pending_poster_job", None)
        self._pending_poster_job = None
        if pending:
            # Sin modal intermedio: el resumen TMDB final lo recoge todo.
            self._launch_poster_thread(
                pending.get("folders") or [],
                pending.get("kinds") or [],
                pending.get("exclude") or [],
                pending.get("tmdb"),
                pending.get("poster_dir"),
            )
            return
        self._set_scan_spinning(False)
        self.btn_posters.setEnabled(True)
        self.btn_posters.setText("🖼️ Descargar portadas")
        text = (
            f"🎵 Portadas de música: {len(downloaded)} descargadas"
            + (f" · {len(already)} ya estaban" if already else "")
            + (f" · {len(errors)} sin encontrar" if errors else "")
        )
        try:
            self.scan_label.setText(text)
        except Exception as exc:  # noqa: BLE001 - nunca lanza
            logger.debug("ui/ocio_posters.py: fallo ignorado %r", exc)
        QMessageBox.information(self._qwidget(), "Descarga de portadas", text)

    def _is_poster_download_path(self, path: Any) -> bool:
        """True si ``path`` está bajo las carpetas de descarga del lote actual."""
        try:
            roots = list(getattr(self, "_poster_download_roots", None) or [])
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_is_poster_download_path fallo ignorado: %r", exc)
            return False
        if not roots or not path:
            return False
        try:
            real = os.path.realpath(str(path))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_is_poster_download_path fallo ignorado: %r", exc)
            return False
        for root in roots:
            try:
                if real == root or real.startswith(root + os.sep):
                    return True
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_posters.py:_is_poster_download_path fallo ignorado: %r", exc)
                continue
        return False

    def _on_poster_progress(self, current: int, total: int, title: str) -> None:
        # Progreso en la TopBar junto al conteo, sin barra azul externa.
        self._set_scan_spinning(True, tip=f"Descargando {current} de {total}")
        short = f"{title[:40]}{'…' if len(title) > 40 else ''}"
        self.scan_label.setText(f"Descargando {current}/{total} · {short}")
        self.scan_label.setToolTip(title)

    def _on_poster_completed(self, payload: object) -> None:
        if self._is_closing():
            return
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(False)
        try:
            last = getattr(self, "_last_scan", None) or {}
            movies_n = int(last.get("movies", 0) or 0)
            series_n = int(last.get("series", 0) or 0)
            episodes = int(last.get("episodes", 0) or 0)
            if not episodes:
                # Compatibilidad con cachés antiguos sin "episodes".
                episodes = len(getattr(self, "_series_episodes", None) or [])
            if movies_n or series_n:
                try:
                    downloads_total = len(getattr(self, "_downloads_items", None) or [])
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)
                    downloads_total = 0
                text = self._scan_summary_text(movies_n, series_n)
                if downloads_total:
                    text += f" · {downloads_total} descargada{'s' if downloads_total != 1 else ''}"
                self.scan_label.setText(text)
                self.scan_label.setToolTip(self._series_tooltip(series_n, episodes))
        except (RuntimeError, TypeError, ValueError):
            pass
        self.btn_posters.setEnabled(True)
        self.btn_posters.setText("🖼️ Descargar portadas")

        if isinstance(payload, dict):
            movies = payload.get("movies") or []
            series = payload.get("series") or []
            downloaded_paths = payload.get("downloaded") or []
            already_had = payload.get("already_had") or []
            errors = payload.get("errors") or []
            error = payload.get("error")
            cancelled = bool(payload.get("cancelled"))
            stale = bool(payload.get("stale"))
        else:
            downloaded_paths, error = [], str(payload) if payload else None
            already_had = []
            errors = []
            movies = []
            series = []
            cancelled = False
            stale = False

        # El lote puede incluir Descargadas: repartir por ruta para no
        # mezclarlas con la biblioteca.
        lib_movies: list[dict[str, Any]] = []
        lib_series: list[dict[str, Any]] = []
        dl_items: list[dict[str, Any]] = []
        for item in list(movies):
            if isinstance(item, dict) and self._is_poster_download_path(item.get("path")):
                item["source"] = "downloads"
                dl_items.append(item)
            else:
                lib_movies.append(item)
        for item in list(series):
            if isinstance(item, dict) and self._is_poster_download_path(item.get("path")):
                item["source"] = "downloads"
                dl_items.append(item)
            else:
                lib_series.append(item)
        movies, series = lib_movies, lib_series
        # El lote tampoco trae junk a Descargadas (juegos/samples/trailers).
        if dl_items:
            try:
                from core.downloads_service import is_excluded_download

                roots = list(getattr(self, "_poster_download_roots", None) or [])
                dl_items = [
                    item
                    for item in dl_items
                    if not is_excluded_download(item.get("path") or "", roots)
                ]
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)

        if error and not cancelled and not stale:
            QMessageBox.warning(self._qwidget(), "Descarga de portadas", str(error))
            return
        # Fase 2C (H6): lote interrumpido u obsoleto: se conservan y
        # recargan los elementos ya completados; el mensaje informa de
        # que quedó incompleto, nunca éxito total ni error de red.

        # Contamos tipos de error para mostrar mensaje más útil
        movies_count = len(movies)
        series_count = len(series)
        shows = build_series_groups(series)
        downloaded_count = len(downloaded_paths)
        already_count = len(already_had)
        errors_count = len(errors)
        total_items = len(already_had) + downloaded_count + errors_count

        summary_parts = [
            f"Total de vídeos: {total_items}",
            f"Películas: {movies_count}",
            f"Episodios: {series_count} ({len(shows)} series)",
        ]
        if dl_items or (getattr(self, "_poster_scopes", None) or {}).get("downloads"):
            summary_parts.append(f"Descargadas: {len(dl_items)}")
        _music_summary = getattr(self, "_music_cover_summary", None) or {}
        if _music_summary:
            summary_parts.append(
                f"Música: {_music_summary.get('downloaded', 0)} portadas nuevas"
                + (
                    f" ({_music_summary.get('errors', 0)} sin encontrar)"
                    if _music_summary.get("errors")
                    else ""
                )
            )
        summary_parts.extend(
            [
                f"Portadas descargadas: {downloaded_count}",
                f"Ya tenían portada: {already_count}",
            ]
        )
        if errors_count:
            summary_parts.append(f"Errores: {errors_count}")
        if error and (cancelled or stale):
            summary_parts.insert(0, str(error))

        # Fase 1: invalidar los pósteres descargados antes de recargar,
        # para que el Home no sirva imágenes obsoletas de la caché.
        try:
            self._invalidate_home_posters(downloaded_paths)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)

        # Reload items with updated posters (series grouped per show).
        # Solo se reemplaza la categoría incluida en el lote: el resto
        # se conserva intacto (p. ej. solo Descargadas no vacía Películas).
        scopes = getattr(self, "_poster_scopes", None) or {}
        if scopes.get("movies", True):
            self.movies_grid.set_items(movies)
        if scopes.get("series", True):
            self._series_episodes = series
            self._refresh_series_grid()
        if dl_items or scopes.get("downloads"):
            by_id: dict[str, int] = {}
            try:
                current = list(getattr(self, "_downloads_items", None) or [])
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)
                current = []
            for index, existing in enumerate(current):
                try:
                    key = str(existing.get("id") or existing.get("path") or "")
                    if key:
                        by_id[key] = index
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)
                    continue
            for item in dl_items:
                if not isinstance(item, dict):
                    continue
                try:
                    key = str(item.get("id") or item.get("path") or "")
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)
                    key = ""
                if key and key in by_id:
                    current[by_id[key]] = item
                else:
                    current.append(item)
            self._downloads_items = current
        try:
            self._load_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_posters.py:_on_poster_completed fallo ignorado: %r", exc)

        if downloaded_count > 0:
            QMessageBox.information(
                self._qwidget(),
                "Descarga de portadas completada",
                "\n".join(summary_parts),
            )
        elif already_count > 0 and not errors_count:
            QMessageBox.information(
                self._qwidget(),
                "Descarga de portadas completada",
                "\n".join(summary_parts),
            )
        elif errors_count and not downloaded_count and not already_count:
            QMessageBox.warning(
                self._qwidget(),
                "Descarga de portadas",
                "\n".join(summary_parts),
            )
        else:
            QMessageBox.information(
                self._qwidget(),
                "Descarga de portadas completada",
                "\n".join(summary_parts),
            )
