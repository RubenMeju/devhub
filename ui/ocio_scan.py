"""Subsistema de ``OcioTab`` (Fase C, troceo de dioses).

Extraidos tal cual de ``ui.ocio_tab``: mismos metodos y
contratos; ``OcioTab`` compone este mixin y la API publica
(senal ``scan_state_changed`` incluida) no cambia.
"""

from __future__ import annotations

from ui.ocio_host import OcioHostAttrs

from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
)

from core.config import update_media_preferences
from core.media_manager import (
    PARTIAL_PREFIX,
    MediaScanThread,
    build_series_groups,
)
from ui.ocio_workers import (
    _DETACHED_WORKERS,  # noqa: F401 - re-export (tests: mod._DETACHED_WORKERS)
    )


import logging

logger = logging.getLogger("ui.ocio_tab")

class OcioScanMixin(OcioHostAttrs):
    def _restore_folders(self) -> None:
        from core.config import sanitize_download_folders

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}
        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")
        music_folder = media_config.get("music_folder", "")
        try:
            download_folders = sanitize_download_folders(media_config.get("download_folders", []))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_restore_folders fallo ignorado: %r", exc)
            download_folders = []

        if movies_folder:
            self.movies_folder_label.setText(f"Películas: {movies_folder}")
        else:
            self.movies_folder_label.setText("Películas: —")

        if series_folder:
            self.series_folder_label.setText(f"Series: {series_folder}")
        else:
            self.series_folder_label.setText("Series: —")

        # Banner discreto solo cuando no hay nada configurado
        try:
            banner = getattr(self, "_folders_banner", None)
            btn = getattr(self, "_btn_banner_settings", None)
            if banner is not None:
                if not movies_folder and not series_folder and not music_folder and not download_folders:
                    banner.setText(
                        "Sin carpetas configuradas. Abre Ajustes para elegir "
                        "dónde están tus películas, series, música y descargas."
                    )
                    banner.setVisible(True)
                    if btn is not None:
                        btn.setVisible(True)
                else:
                    banner.setVisible(False)
                    if btn is not None:
                        btn.setVisible(False)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_restore_folders fallo ignorado: %r", exc)

    def _select_movies_folder(self) -> None:
        current = self.movies_folder_label.text().replace("Películas: ", "").replace("—", "")
        start_dir = Path(current).expanduser() if current else Path.home()
        folder = QFileDialog.getExistingDirectory(
            self._qwidget(),
            "Seleccionar carpeta de películas",
            str(start_dir),
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return

        previous = self.movies_folder_label.text()
        self.movies_folder_label.setText(f"Películas: {folder}")
        if not self._save_media_config("movies_folder", folder):
            # M-1: fallo de persistencia: restaurar etiqueta y no escanear
            # una ruta que no quedó guardada.
            self.movies_folder_label.setText(previous)
            return
        self._start_scan()

    def _select_series_folder(self) -> None:
        current = self.series_folder_label.text().replace("Series: ", "").replace("—", "")
        start_dir = Path(current).expanduser() if current else Path.home()
        folder = QFileDialog.getExistingDirectory(
            self._qwidget(),
            "Seleccionar carpeta de series",
            str(start_dir),
            QFileDialog.Option.ShowDirsOnly | QFileDialog.Option.DontResolveSymlinks,
        )
        if not folder:
            return

        previous = self.series_folder_label.text()
        self.series_folder_label.setText(f"Series: {folder}")
        if not self._save_media_config("series_folder", folder):
            self.series_folder_label.setText(previous)
            return
        self._start_scan()

    def _save_media_config(self, key: str, value: Any) -> bool:
        """Parcial vía update_media_preferences (sin dict obsoleto).

        Retorna True si se persistió; False si falló (M-1: la etiqueta y
        el escaneo los decide el llamante; aquí se realinea la memoria
        al valor persistido y se avisa sin afirmar éxito).

        M-1a: en ambos casos se notifica ``_on_config_fresh`` para que el
        propietario (MainWindow) realinee window/ocio/tasks al mismo
        objeto y no quede ninguna copia obsoleta.
        """
        try:
            if key == "movies_folder":
                _fresh, _res = update_media_preferences(
                    movies_folder=value
                )
            elif key == "series_folder":
                _fresh, _res = update_media_preferences(
                    series_folder=value
                )
            elif key == "music_folder":
                _fresh, _res = update_media_preferences(
                    music_folder=value
                )
            else:
                from core.config import update_config as _uc

                def _mut(c: dict[str, Any], _k: str = key, _v: Any = value) -> None:
                    # M-1b: mutador explícito, sin `or` secuencial.
                    media = c.get("media")
                    if not isinstance(media, dict):
                        media = {}
                        c["media"] = media
                    media[_k] = _v

                _fresh, _res = _uc(_mut)
            self.config = _fresh
            self._notify_config_fresh(_fresh)
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_save_media_config fallo ignorado: %r", exc)
        # M-1: no fingir guardado; realinear al valor persistido.
        try:
            from core.config import load_config as _load

            persisted = _load()
            if isinstance(persisted, dict):
                self.config = persisted
                self._notify_config_fresh(persisted)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_save_media_config fallo ignorado: %r", exc)
        try:
            QMessageBox.warning(
                self._qwidget(),
                "Carpeta multimedia",
                "No se pudo guardar la carpeta. "
                "Se mantiene el último valor guardado.",
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_save_media_config fallo ignorado: %r", exc)
        return False

    def maybe_start_scan_on_startup(self) -> bool:
        """Escaneo de arranque diferido (lo programa MainWindow tras
        mostrar la ventana). Respeta ``scan_on_startup`` y la presencia
        de carpetas; idempotente (no-op si ya hay un escaneo en curso,
        en cierre o sin nada que escanear). Nunca lanza."""
        try:
            if self._is_closing() or self._is_scanning:
                logger.debug(
                    "ui/ocio_scan.py:maybe_start_scan_on_startup omitido "
                    "(cerrando o ya escaneando)"
                )
                return False
            from core.config import sanitize_download_folders

            media_config = self.config.get("media", {})
            if not isinstance(media_config, dict):
                media_config = {}
            if not media_config.get("scan_on_startup", True):
                logger.debug(
                    "ui/ocio_scan.py:maybe_start_scan_on_startup omitido "
                    "(scan_on_startup desactivado)"
                )
                return False
            try:
                download_folders = sanitize_download_folders(
                    media_config.get("download_folders", [])
                )
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_scan.py:maybe_start_scan_on_startup fallo ignorado: %r", exc)
                download_folders = []
            # La música nunca se escanea en automático: su índice se
            # carga desde caché al abrir y solo se refresca a mano
            # desde la página Música (start_music_scan).
            if not (
                media_config.get("movies_folder", "")
                or media_config.get("series_folder", "")
                or download_folders
            ):
                logger.debug(
                    "ui/ocio_scan.py:maybe_start_scan_on_startup omitido "
                    "(sin carpetas configuradas)"
                )
                return False
            started = bool(self._start_scan())
            if started:
                logger.info(
                    "ui/ocio_scan.py:escaneo de biblioteca al abrir iniciado"
                )
            else:
                logger.debug(
                    "ui/ocio_scan.py:maybe_start_scan_on_startup no inició "
                    "escaneo (guardia de _start_scan)"
                )
            return started
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:maybe_start_scan_on_startup fallo ignorado: %r", exc)
            return False

    def _emit_scan_state(self) -> None:
        """Avisa a la ventana si hay escaneo (vídeo o música) en curso.
        Best-effort: nunca lanza ni toca la UI de Ocio."""
        try:
            active = bool(getattr(self, "_is_scanning", False))
            if not active:
                thread = getattr(self, "_music_thread", None)
                if thread is not None:
                    try:
                        active = bool(thread.isRunning())
                    except (RuntimeError, AttributeError):
                        active = False
            text = ""
            label = getattr(self, "scan_label", None)
            if label is not None:
                try:
                    text = str(label.text() or "")
                except (RuntimeError, AttributeError):
                    text = ""
            self.scan_state_changed.emit(active, text)
        except (RuntimeError, AttributeError, TypeError):
            pass

    def _start_scan(self) -> bool:
        """Inicia el escaneo si no hay otro en curso (Fase 1, F2).

        Retorna True si se inició un worker, False si no (ya en curso o
        sin carpetas). Los llamantes (Ajustes) usan el retorno para no
        dejar «Escaneando…» congelado cuando nada se inició.

        Cadena: películas → series → descargas (una fase por carpeta;
        las descargas autodetectan peli/episodio con kind=None).
        """
        if self._is_scanning:
            self._set_scan_busy_note()
            return False
        if self._is_closing():
            return False

        from core.config import sanitize_download_folders

        media_config = self.config.get("media", {})
        if not isinstance(media_config, dict):
            media_config = {}

        movies_folder = media_config.get("movies_folder", "")
        series_folder = media_config.get("series_folder", "")
        try:
            download_folders = sanitize_download_folders(
                media_config.get("download_folders", [])
            )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_start_scan fallo ignorado: %r", exc)
            download_folders = []

        if not movies_folder and not series_folder and not download_folders:
            self._set_scan_no_folders_note()
            return False

        self._is_scanning = True
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText("Escaneando...")
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        self._set_scan_spinning(True, tip="Escaneando bibliotecas…")

        # Cola de fases: la biblioteca nunca se limpia al iniciar (H6).
        queue: list[tuple[Path, str]] = []
        if movies_folder and series_folder:
            self._scan_mode = "both"
            self._movies_folder = Path(movies_folder)
            self._series_folder = Path(series_folder)
            queue.append((Path(movies_folder), "movies"))
            queue.append((Path(series_folder), "series"))
        elif movies_folder:
            self._scan_target = Path(movies_folder)
            self._scan_mode = "movies"
            queue.append((Path(movies_folder), "movies"))
        elif series_folder:
            self._scan_target = Path(series_folder)
            self._scan_mode = "series"
            queue.append((Path(series_folder), "series"))
        else:
            self._scan_mode = "downloads"
        for folder in download_folders:
            try:
                queue.append((Path(str(folder)).expanduser(), "downloads"))
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_scan.py:_start_scan fallo ignorado: %r", exc)
                continue
        if not queue:
            # Sin carpetas de vídeo/descargas nada que escanear aquí:
            # la música solo se escanea a mano desde su página.
            self._is_scanning = False
            self.btn_scan.setEnabled(True)
            self.btn_scan.setText("🔄 Escanear bibliotecas")
            self.progress_bar.setVisible(False)
            self._set_scan_spinning(False)
            try:
                self.scan_label.setText(
                    "Sin carpetas de vídeo. La música se busca desde la página Música.")
            except RuntimeError:
                pass
            self._emit_scan_state()
            return False

        # H6: no se limpia la biblioteca anterior al iniciar. Los grids
        # solo se actualizan al recibir resultados (éxito: reemplazo;
        # parcial: fusión sin duplicados). Ante fallo se conserva todo.

        # Start scanning
        self._pending_partial = None
        self._scan_movies_seen = 0
        self._scan_series_seen = 0
        self._scan_downloads_seen = 0
        self._scan_queue = queue[1:]
        try:
            self._btn_scan_retry.setVisible(False)
        except RuntimeError:
            pass
        first_folder, first_mode = queue[0]
        self._scan_one(first_folder, first_mode)
        # La música NO se escanea aquí (ni en arranque ni con este
        # botón): solo a mano desde la página Música (start_music_scan).
        self._emit_scan_state()
        return True

    def _scan_one(self, folder: Path, mode: str) -> None:
        # Descargas: kind=None (autodetecta peli/episodio por nombre).
        kind = "movie" if mode == "movies" else ("series" if mode == "series" else None)
        # No sobrescribir un worker en marcha: retirarlo y conservar la
        # referencia hasta finished evita destruir un QThread en run().
        old = getattr(self, "_scan_thread", None)
        try:
            if old is not None and old.isRunning():
                retired = getattr(self, "_retired_scan_threads", None)
                if not isinstance(retired, list):
                    retired = []
                    self._retired_scan_threads = retired
                try:
                    old.requestInterruption()
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_scan.py:_scan_one fallo ignorado: %r", exc)
                retired.append(old)
                try:
                    old.finished.connect(lambda _r=retired, _t=old: _r.remove(_t) if _t in _r else None)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("ui/ocio_scan.py:_scan_one fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_scan_one fallo ignorado: %r", exc)
        thread = MediaScanThread(self._media_manager, folder, kind=kind, parent=self._qwidget())
        if not self._track_worker(thread):
            try:
                thread.setParent(None)
                thread.deleteLater()
            except RuntimeError:
                pass
            self._scan_thread = None
            self._is_scanning = False
            try:
                self._set_scan_spinning(False)
                self.btn_scan.setEnabled(True)
                self.btn_scan.setText("🔄 Escanear bibliotecas")
            except RuntimeError:
                pass
            self._emit_scan_state()
            return
        self._scan_thread = thread
        self._scan_current_mode = mode
        self._scan_current_folder = folder
        self._scan_thread.progress.connect(self._on_scan_progress)
        self._scan_thread.scan_completed.connect(
            lambda e: self._on_scan_completed(e, mode)
        )
        self._scan_thread.start()

    def _start_music_scan(self, music_folder: str) -> bool:
        """Escanea la carpeta musical sin bloquear el escaneo de vídeo."""
        if not music_folder or self._is_closing():
            return False
        old = getattr(self, "_music_thread", None)
        try:
            if old is not None and old.isRunning():
                return False
        except RuntimeError:
            self._music_thread = None
        try:
            # La caché vieja no debe pisar el escaneo fresco al llegar.
            _cache = getattr(self, "_music_cache_thread", None)
            if _cache is not None and _cache.isRunning():
                _cache.requestInterruption()
        except RuntimeError:
            pass
        try:
            from core.music_manager import MusicScanThread

            thread = MusicScanThread(music_folder, parent=self._qwidget())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_start_music_scan fallo ignorado: %r", exc)
            return False
        if not self._track_worker(thread):
            try:
                thread.setParent(None)
                thread.deleteLater()
            except RuntimeError:
                pass
            return False
        self._music_thread = thread
        try:
            self._scan_current_music_folder = str(music_folder)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_start_music_scan fallo ignorado: %r", exc)
        try:
            thread.progress.connect(self._on_music_progress)
        except RuntimeError:
            pass
        try:
            thread.scan_completed.connect(self._on_music_completed)
        except RuntimeError:
            pass
        try:
            self._set_scan_spinning(True, tip="Escaneando música…")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_start_music_scan fallo ignorado: %r", exc)
        try:
            thread.start()
        except RuntimeError:
            self._music_thread = None
            return False
        self._emit_scan_state()
        return True

    def _on_scan_state_music(self, _active: bool = False, _text: str = "") -> None:
        """Refleja en la página Música solo el escaneo musical (busy)."""
        try:
            running = False
            thread = getattr(self, "_music_thread", None)
            if thread is not None:
                try:
                    running = bool(thread.isRunning())
                except RuntimeError:
                    running = False
            stack = getattr(self, "_home_stack", None)
            mp = getattr(stack, "music_page", None)
            setter = getattr(mp, "set_scan_busy", None)
            if callable(setter):
                setter(running)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_on_scan_state_music fallo ignorado: %r", exc)

    def _on_music_progress(self, files_seen: int, tracks_found: int) -> None:
        try:
            self._set_scan_spinning(True, tip=f"Escaneando música… {files_seen} archivos")
            base = (self.scan_label.text() or "").strip()
            if "🎵" not in base:
                suffix = f" · 🎵 {tracks_found} canciones"
                self.scan_label.setText(f"{base}{suffix}" if base else f"🎵 {tracks_found} canciones")
        except RuntimeError:
            pass

    def _on_music_completed(self, error: str | None) -> None:
        thread = getattr(self, "_music_thread", None)
        results = getattr(thread, "results", None) if thread is not None else None
        self._music_thread = None
        try:
            if thread is not None:
                # finished llega al salir de run(): borrar ahí es
                # seguro (aquí solo limpiamos la referencia). Sin
                # esto, los QThread terminados se acumulaban como
                # hijos del widget en cada escaneo.
                thread.finished.connect(thread.deleteLater)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin borrar si falla
            logger.debug("ui/ocio_scan.py: fallo ignorado %r", exc)
        if self._is_closing():
            return
        if error:
            # "cancelado": limpieza silenciosa (cierre/cambio de
            # carpeta), sin mensaje de error en la etiqueta.
            if error != "cancelado":
                try:
                    self.scan_label.setText(f"No se pudo escanear música: {error}")
                except RuntimeError:
                    pass
            self._emit_scan_state()
            return
        tracks = [dict(t) for t in (results or []) if isinstance(t, dict)]
        folder = str(getattr(self, "_scan_current_music_folder", None) or "")
        # La carpeta cambió durante el escaneo: descartar el resultado
        # de la carpeta anterior (la caché/memoria ya se invalidaron).
        try:
            _current = str(
                (self.config.get("media") or {}).get("music_folder", "") or "")
        except Exception:  # noqa: BLE001 - sin contraste si la config falla
            _current = folder
        if folder and _current and folder != _current:
            self._emit_scan_state()
            return
        # Construcción + persistencia en fondo (F3): publicar,
        # guardar caché, podar portadas y etiquetar ocurren al
        # terminar MusicBuildThread (ver _on_music_build_completed
        # y _after_scan_build); vacío aplica síncrono al momento.
        self._start_music_build(tracks, folder, mode="scan")

    def _apply_music_tracks(self, tracks: Any, folder: str) -> None:
        """Construye la biblioteca desde tracks planos y la publica.

        Camino SÍNCRONO (construcción en el hilo GUI): lo usan los
        tests y la invalidación por carpeta vacía. Escaneo manual,
        caché y portadas construyen en fondo (``MusicBuildThread``,
        F3) y publican por el mismo ``_publish_music_library``.
        """
        rows = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        try:
            from core.music_manager import build_music_groups, build_music_library
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_apply_music_tracks fallo ignorado: %r", exc)
            build_music_groups = None  # type: ignore[assignment]
            build_music_library = None  # type: ignore[assignment]
        groups: list[dict[str, Any]] = []
        artists: list[dict[str, Any]] = []
        collections: list[dict[str, Any]] = []
        try:
            try:
                from pathlib import Path as _P

                _root = _P(str(folder or "")).name
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_scan.py:_apply_music_tracks fallo ignorado: %r", exc)
                _root = ""
            if callable(build_music_library):
                lib = build_music_library(rows, root_name=_root or "Música")
                artists = [dict(a) for a in (lib.get("artists") or []) if isinstance(a, dict)]
                collections = [dict(c) for c in (lib.get("collections") or []) if isinstance(c, dict)]
                groups = [dict(g) for g in (lib.get("albums") or []) if isinstance(g, dict)]
                # Playlists .m3u/.m3u8 del disco como colecciones extra.
                try:
                    from core.music_manager import load_music_playlists

                    if folder:
                        collections.extend(load_music_playlists(folder, rows))
                except Exception as exc:  # noqa: BLE001 - nunca lanza: las playlists son extra
                    logger.debug("ui/ocio_scan.py:_apply_music_tracks playlists fallo ignorado: %r", exc)
            elif callable(build_music_groups):
                groups = build_music_groups(rows, root_name=_root or "Música")
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_apply_music_tracks fallo ignorado: %r", exc)
            groups = []
            artists = []
            collections = []
        self._publish_music_library(rows, groups, artists, collections)

    def _publish_music_library(
        self, rows: list[dict[str, Any]], groups: list[dict[str, Any]],
        artists: list[dict[str, Any]], collections: list[dict[str, Any]],
    ) -> None:
        """Asigna los modelos musicales y los publica (página + Home).

        Único punto de publicación (hilo GUI), compartido por la ruta
        síncrona (``_apply_music_tracks``) y la construcción en fondo
        (``MusicBuildThread``, F3).
        """
        self._music_items = rows
        self._music_groups = groups
        self._music_artists = artists
        self._music_collections = collections
        # Página Música dedicada: push directo además del rebuild del
        # Home (con _home_ready=False el rebuild no llega a la página).
        try:
            _stack = getattr(self, "_home_stack", None)
            _mp = getattr(_stack, "music_page", None)
            if _mp is not None:
                _mp.set_library(
                    artists=artists, albums=groups,
                    tracks=rows, collections=collections)
                try:
                    _watched_fn = getattr(self, "_watched_paths", None)
                    if callable(_watched_fn):
                        _mp.set_watched_paths(_watched_fn())
                except Exception as exc:  # noqa: BLE001 - sin ✓ frescos si falla
                    logger.debug("ui/ocio_scan.py:_publish_music_library watched fallo ignorado: %r", exc)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_publish_music_library página fallo ignorado: %r", exc)
        try:
            self._refresh_home_music()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_publish_music_library home fallo ignorado: %r", exc)

    # ------------------------------------------------------------------
    # Construcción/persistencia en fondo (F3): la agrupación, el
    # rglob de playlists, el volcado de caché y la poda de portadas
    # ya no corren en el hilo GUI.
    # ------------------------------------------------------------------
    def _start_music_build(
        self, tracks: Any, folder: str, *, mode: str = "scan",
        load_playlists: bool = True,
    ) -> bool:
        """Construye la biblioteca en fondo y publica al terminar.

        Modos: ``scan`` (manual: publica + persiste + etiqueta),
        ``cache`` (arranque: publica) y ``covers`` (portadas nuevas:
        reasigna sin tocar página ni pistas). Sin pistas es síncrono
        (instantáneo). Devuelve True si arrancó o aplicó.
        """
        try:
            rows = [dict(t) for t in (tracks or []) if isinstance(t, dict)]
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin construir
            logger.debug("ui/ocio_scan.py:_start_music_build fallo ignorado: %r", exc)
            return False
        if not rows:
            return self._apply_music_sync(rows, folder, mode)
        old = getattr(self, "_music_build_thread", None)
        if old is not None:
            try:
                old.requestInterruption()
            except Exception as exc:  # noqa: BLE001 - dibujo defensivo
                logger.debug("ui/ocio_scan.py: fallo ignorado %r", exc)
        try:
            from core.music_manager import MusicBuildThread

            thread = MusicBuildThread(
                rows, folder, load_playlists=load_playlists, mode=mode,
                parent=self._qwidget())
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback síncrono
            logger.debug("ui/ocio_scan.py:_start_music_build hilo fallo ignorado: %r", exc)
            return self._apply_music_sync(rows, folder, mode)
        if not self._track_worker(thread):
            try:
                thread.setParent(None)
                thread.deleteLater()
            except RuntimeError:
                pass
            return self._apply_music_sync(rows, folder, mode)
        self._music_build_thread = thread
        try:
            thread.build_completed.connect(self._on_music_build_completed)
        except RuntimeError:
            pass
        try:
            thread.start()
        except RuntimeError:
            self._music_build_thread = None
            return self._apply_music_sync(rows, folder, mode)
        return True

    def _apply_music_sync(
        self, rows: list[dict[str, Any]], folder: str, mode: str,
    ) -> bool:
        """Aplicación síncrona (vacío o si el hilo no arranca)."""
        if mode == "covers":
            return False  # sin fondo: se conserva lo anterior
        try:
            self._apply_music_tracks(rows, folder)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin aplicar
            logger.debug("ui/ocio_scan.py:_apply_music_sync fallo ignorado: %r", exc)
            return False
        if mode == "scan":
            self._after_scan_build(rows, folder)
        elif mode == "cache":
            logger.info(
                "ui/ocio_scan.py:biblioteca musical cargada desde caché (%d canciones)",
                len(rows))
        return True

    def _music_current_folder(self) -> str:
        """Carpeta de música vigente en config ("" si no se puede leer)."""
        try:
            media = self.config.get("media") if isinstance(
                getattr(self, "config", None), dict) else None
            return str((media or {}).get("music_folder", "") or "")
        except Exception:  # noqa: BLE001 - sin contraste si la config falla
            return ""

    def _on_music_build_completed(self) -> None:
        """Publica en el hilo GUI lo construido por ``MusicBuildThread``."""
        thread = getattr(self, "_music_build_thread", None)
        if thread is None:
            return
        self._music_build_thread = None
        results = getattr(thread, "results", None)
        folder = str(getattr(thread, "_folder", "") or "")
        rows = list(getattr(thread, "_tracks", None) or [])
        mode = str(getattr(thread, "_mode", "scan") or "scan")
        try:
            thread.finished.connect(thread.deleteLater)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin borrar si falla
            logger.debug("ui/ocio_scan.py: fallo ignorado %r", exc)
        if self._is_closing() or results is None:
            return
        groups, artists, collections = results
        if mode == "covers":
            # Portadas nuevas: reasigna modelos conservando las
            # playlists ya publicadas (sin tocar página ni pistas).
            playlists = [
                dict(c) for c in (getattr(self, "_music_collections", None) or [])
                if isinstance(c, dict) and c.get("kind") == "musicplaylist"
            ]
            self._music_artists = artists
            self._music_groups = groups
            self._music_collections = collections + playlists
            try:
                self._refresh_home_music()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: sin refresco
                logger.debug(
                    "ui/ocio_scan.py:_on_music_build_completed home "
                    "fallo ignorado: %r", exc)
            return
        # La carpeta cambió durante la construcción: descartar (misma
        # guarda que escaneo manual y caché).
        current = self._music_current_folder()
        if folder and current and folder != current:
            if mode == "scan":
                self._emit_scan_state()
            return
        self._publish_music_library(rows, groups, artists, collections)
        if mode == "scan":
            self._after_scan_build(rows, folder)
        elif mode == "cache":
            logger.info(
                "ui/ocio_scan.py:biblioteca musical cargada desde caché (%d canciones)",
                len(rows))

    def _after_scan_build(
        self, rows: list[dict[str, Any]], folder: str,
    ) -> None:
        """Tras publicar (escaneo manual): persiste en fondo + etiqueta.

        El volcado de caché y la poda de portadas corren en
        ``MusicPersistThread``; el conjunto ``keep`` se recoge aquí
        en memoria desde los modelos ya publicados (barato). Sin
        pistas no se poda (comportamiento histórico), pero la caché
        vacía sí se guarda.
        """
        try:
            keep: set[str] | None = None
            if rows:
                keep = set()

                def _collect(node: Any) -> None:
                    if isinstance(node, dict):
                        for _key in ("cover", "poster", "cover_path"):
                            _val = node.get(_key)
                            if isinstance(_val, str) and _val:
                                keep.add(_val)
                        for _val in node.values():
                            _collect(_val)
                    elif isinstance(node, (list, tuple)):
                        for _val in node:
                            _collect(_val)

                _collect(rows)
                _collect(getattr(self, "_music_groups", None) or [])
                _collect(getattr(self, "_music_artists", None) or [])
            from core.music_manager import MusicPersistThread

            thread = MusicPersistThread(rows, folder, keep, parent=self._qwidget())
            if self._track_worker(thread):
                self._music_persist_thread = thread
                try:
                    thread.persist_completed.connect(
                        self._on_music_persist_completed)
                except RuntimeError:
                    pass
                thread.start()
            else:
                try:
                    thread.setParent(None)
                    thread.deleteLater()
                except RuntimeError:
                    pass
        except Exception as exc:  # noqa: BLE001 - nunca lanza: la UI ya está aplicada
            logger.debug(
                "ui/ocio_scan.py:_after_scan_build persist fallo "
                "ignorado: %r", exc)
        try:
            base = (self.scan_label.text() or "").strip()
            if rows:
                extra = f"🎵 {len(rows)} canciones"
                if "🎵" not in base:
                    self.scan_label.setText(f"{base} · {extra}" if base else extra)
                    self.scan_label.setToolTip(extra)
        except RuntimeError:
            pass
        self._emit_scan_state()

    def _on_music_persist_completed(self) -> None:
        thread = getattr(self, "_music_persist_thread", None)
        self._music_persist_thread = None
        try:
            if thread is not None:
                thread.finished.connect(thread.deleteLater)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin borrar si falla
            logger.debug("ui/ocio_scan.py: fallo ignorado %r", exc)

    def _republish_music_collections(self, folder: str) -> None:
        """Relee solo las playlists del disco y refresca Colecciones.

        Tras guardar/renombrar/borrar una lista: no se re-escanea la
        biblioteca (las pistas ya están en memoria); se sustituyen
        las tarjetas ``musicplaylist`` por las recién leídas y se
        re-publica la página Música con los modelos vigentes. La
        relectura (``rglob``) corre en fondo (F3).
        """
        try:
            rows = list(getattr(self, "_music_items", None) or [])
            from core.music_manager import MusicPlaylistsThread

            thread = MusicPlaylistsThread(folder, rows, parent=self._qwidget())
            if not self._track_worker(thread):
                try:
                    thread.setParent(None)
                    thread.deleteLater()
                except RuntimeError:
                    pass
                from core.music_manager import load_music_playlists

                self._apply_republished_playlists(
                    folder, load_music_playlists(folder, rows))
                return
            self._music_playlists_thread = thread
            try:
                thread.playlists_loaded.connect(
                    self._on_music_playlists_reloaded)
            except RuntimeError:
                pass
            thread.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: la lista ya está en disco
            logger.debug(
                "ui/ocio_scan.py:_republish_music_collections fallo "
                "ignorado: %r", exc)

    def _apply_republished_playlists(self, folder: str, fresh: Any) -> None:
        """Fusiona las playlists releídas y re-publica la página."""
        rows = list(getattr(self, "_music_items", None) or [])
        kept = [
            dict(c) for c in (getattr(self, "_music_collections", None) or [])
            if isinstance(c, dict)
            and str(c.get("kind") or "") != "musicplaylist"
        ]
        self._music_collections = kept + [
            dict(c) for c in (fresh or []) if isinstance(c, dict)
        ]
        try:
            _stack = getattr(self, "_home_stack", None)
            _mp = getattr(_stack, "music_page", None) if _stack is not None else None
            if _mp is not None:
                _mp.set_library(
                    artists=list(getattr(self, "_music_artists", None) or []),
                    albums=list(getattr(self, "_music_groups", None) or []),
                    tracks=rows,
                    collections=self._music_collections)
        except Exception as exc:  # noqa: BLE001 - sin refresco visual si falla
            logger.debug(
                "ui/ocio_scan.py:_apply_republished_playlists página "
                "fallo ignorado: %r", exc)

    def _on_music_playlists_reloaded(self) -> None:
        thread = getattr(self, "_music_playlists_thread", None)
        if thread is None:
            return
        self._music_playlists_thread = None
        results = getattr(thread, "results", None) or []
        folder = str(getattr(thread, "_folder", "") or "")
        try:
            thread.finished.connect(thread.deleteLater)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin borrar si falla
            logger.debug("ui/ocio_scan.py: fallo ignorado %r", exc)
        if self._is_closing():
            return
        # La carpeta cambió durante la relectura: descartar.
        current = self._music_current_folder()
        if folder and current and folder != current:
            return
        self._apply_republished_playlists(folder, results)

    def load_cached_music(self) -> bool:
        """Carga el índice musical persistido (arranque, sin escanear).

        Asíncrono (Fase 3): leer+parsear el JSON (hasta 128 MB) en
        el hilo GUI congelaba el arranque con bibliotecas grandes;
        el hilo carga y ``_on_music_cache_loaded`` aplica, como el
        escaneo manual. Devuelve True si la carga ARRANCÓ.
        """
        try:
            media = self.config.get("media") if isinstance(self.config, dict) else None
            folder = str((media or {}).get("music_folder", "") or "").strip()
            if not folder:
                return False
            old = getattr(self, "_music_cache_thread", None)
            try:
                if old is not None and old.isRunning():
                    return True  # ya cargando: no duplicar
            except RuntimeError:
                self._music_cache_thread = None
            from core.music_manager import MusicCacheLoadThread

            thread = MusicCacheLoadThread(folder, parent=self._qwidget())
            if not self._track_worker(thread):
                try:
                    thread.setParent(None)
                    thread.deleteLater()
                except RuntimeError:
                    pass
                return False
            self._music_cache_thread = thread
            try:
                thread.load_completed.connect(self._on_music_cache_loaded)
            except RuntimeError:
                pass
            try:
                thread.start()
            except RuntimeError:
                self._music_cache_thread = None
                return False
            return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin caché si falla
            logger.debug("ui/ocio_scan.py:load_cached_music fallo ignorado: %r", exc)
            return False

    def _on_music_cache_loaded(self, error: str | None) -> None:
        thread = getattr(self, "_music_cache_thread", None)
        results = getattr(thread, "results", None) if thread is not None else None
        folder = str(getattr(thread, "_folder", "") or "") if thread is not None else ""
        self._music_cache_thread = None
        try:
            if thread is not None:
                # finished llega al salir de run(): borrar ahí es
                # seguro (aquí solo limpiamos la referencia).
                thread.finished.connect(thread.deleteLater)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin borrar si falla
            logger.debug("ui/ocio_scan.py: fallo ignorado %r", exc)
        if self._is_closing() or error or results is None:
            return
        # La carpeta cambió durante la carga: descartar (misma
        # guarda que el escaneo manual en _on_music_completed).
        try:
            media = self.config.get("media") if isinstance(
                getattr(self, "config", None), dict) else None
            current = str((media or {}).get("music_folder", "") or "").strip()
        except Exception:  # noqa: BLE001 - sin contraste si la config falla
            current = folder
        if folder and current and folder != current:
            return
        self._scan_current_music_folder = folder
        # Construcción en fondo (F3): publicar al terminar el hilo
        # (el log de carga vive en _on_music_build_completed).
        self._start_music_build(results, folder, mode="cache")

    def start_music_scan(self) -> bool:
        """Escaneo musical SOLO manual (botón de la página Música)."""
        try:
            media = self.config.get("media") if isinstance(self.config, dict) else None
            folder = str((media or {}).get("music_folder", "") or "").strip()
            if not folder:
                try:
                    self.scan_label.setText(
                        "Configura la carpeta de música en Ajustes para escanearla.")
                except RuntimeError:
                    pass
                return False
            return bool(self._start_music_scan(folder))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:start_music_scan fallo ignorado: %r", exc)
            return False

    def _music_folder_changed(self) -> None:
        """Invalida caché y memoria tras cambiar/borrar la carpeta musical."""
        try:
            from core.music_cache import delete_music_library

            delete_music_library()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: se limpia la memoria igualmente
            logger.debug("ui/ocio_scan.py:_music_folder_changed caché fallo ignorado: %r", exc)
        try:
            media = self.config.get("media") if isinstance(self.config, dict) else None
            folder = str((media or {}).get("music_folder", "") or "").strip()
            self._scan_current_music_folder = folder
            self._apply_music_tracks([], folder)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_music_folder_changed fallo ignorado: %r", exc)
        try:
            self.scan_label.setText(
                "Carpeta de música cambiada: pulsa «Buscar música nueva» en la página Música.")
        except RuntimeError:
            pass

    def _refresh_home_music(self) -> None:
        """Refresca solo el modelo musical del Home (sin rebuild completo)."""
        try:
            self._rebuild_home_rows()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_refresh_home_music fallo ignorado: %r", exc)

    def _shows_count(self, episodes: list[dict[str, Any]] | None = None) -> int:
        """Número de series (shows) a partir de la lista de episodios.

        El escáner devuelve un dict por capítulo; la parrilla agrupa
        por serie con ``build_series_groups``. Contar la lista plana
        daría capítulos (p. ej. 1777) en vez de series (p. ej. 13).
        """
        eps = episodes if episodes is not None else getattr(self, "_series_episodes", None) or []
        try:
            return len(build_series_groups([e for e in eps if isinstance(e, dict)]))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_shows_count fallo ignorado: %r", exc)
            return 0

    def _on_scan_progress(self, files_seen: int, movies_count: int, series_count: int) -> None:
        # El progreso vive en la TopBar: spinner + conteo, sin barra azul.
        # ``series_count`` del worker son CAPÍTULOS vistos hasta ahora
        # (el escáner emite un dict por episodio), no series: se rotula
        # como episodios para no confundir. Se suman los acumulados de
        # las fases anteriores. La fase de descargas suma a su propio
        # contador (no infla películas/episodios de la biblioteca).
        current_mode = getattr(self, "_scan_current_mode", None)
        if current_mode == "downloads":
            try:
                movies_total = int(getattr(self, "_scan_movies_seen", 0) or 0)
            except (TypeError, ValueError):
                movies_total = 0
            try:
                episodes_total = int(getattr(self, "_scan_series_seen", 0) or 0)
            except (TypeError, ValueError):
                episodes_total = 0
        else:
            try:
                movies_total = int(getattr(self, "_scan_movies_seen", 0) or 0) + int(movies_count or 0)
            except (TypeError, ValueError):
                movies_total = int(movies_count or 0)
            try:
                episodes_total = int(getattr(self, "_scan_series_seen", 0) or 0) + int(series_count or 0)
            except (TypeError, ValueError):
                episodes_total = int(series_count or 0)
        try:
            downloads_total = int(getattr(self, "_scan_downloads_seen", 0) or 0) + int(movies_count or 0) + int(series_count or 0)
        except (TypeError, ValueError):
            downloads_total = int(movies_count or 0) + int(series_count or 0)
        self._set_scan_spinning(True, tip=f"Escaneando… {files_seen} archivos")
        text = f"{movies_total} películas · {episodes_total} episodios"
        if downloads_total:
            text += f" · {downloads_total} descargadas"
        self.scan_label.setText(text)

    def _retry_scan(self) -> None:
        """Reintento explícito tras fallo o aviso parcial (Fase 1, F2).

        Nunca duplica workers: si ya hay uno activo solo informa.
        """
        if self._is_scanning:
            self._set_scan_busy_note()
            return
        self._start_scan()

    def _set_scan_busy_note(self) -> None:
        """Avisa de que ya hay un escaneo en curso (sin tocar el progreso)."""
        try:
            self.scan_label.setText("Ya hay un escaneo en curso…")
        except RuntimeError:
            pass

    def _set_scan_no_folders_note(self) -> None:
        """Indica cómo configurar carpetas en vez de terminar en silencio."""
        try:
            # Texto corto en la TopBar (el bloque derecho es de ancho fijo):
            # el detalle largo vive en el banner + tooltip, sin saltos.
            self.scan_label.setText("Sin carpetas. Abre Ajustes.")
            self.scan_label.setToolTip(
                "Abre Ajustes para elegir dónde están tus películas, "
                "series, música y descargas."
            )
        except RuntimeError:
            pass
        try:
            banner = getattr(self, "_folders_banner", None)
            btn = getattr(self, "_btn_banner_settings", None)
            if banner is not None:
                banner.setText(
                    "Sin carpetas configuradas. Abre Ajustes para elegir "
                    "dónde están tus películas, series, música y descargas."
                )
                banner.setVisible(True)
            if btn is not None:
                btn.setVisible(True)
        except RuntimeError:
            pass

    def _tick_spinner(self) -> None:
        """Avanza un paso del spinner de actividad de la TopBar."""
        try:
            frames = getattr(self, "_spinner_frames", None) or ["⟳"]
            self._spinner_frame = (getattr(self, "_spinner_frame", 0) + 1) % len(frames)
            spinner = getattr(self, "_scan_spinner", None)
            timer = getattr(self, "_spinner_timer", None)
            # El spinner reserva su hueco siempre (ancho fijo): solo anima
            # cuando el timer está activo, sin mostrar/ocultar el widget
            # (evita saltos de 22 px en la fila de conteo).
            if spinner is not None and timer is not None and timer.isActive():
                spinner.setText(frames[self._spinner_frame])
        except RuntimeError:
            pass

    def _set_scan_spinning(self, active: bool, tip: str = "") -> None:
        """Activa o para el spinner junto al conteo (TopBar).

        El widget NUNCA se oculta: su ancho (18 px fijos) queda siempre
        reservado dentro del bloque derecho de ancho fijo, así activar o
        parar el spinner no desplaza ni el conteo ni los botones de la
        TopBar. En reposo solo se vacía el texto.
        """
        try:
            spinner = getattr(self, "_scan_spinner", None)
            timer = getattr(self, "_spinner_timer", None)
            if spinner is None:
                return
            if active:
                frames = getattr(self, "_spinner_frames", None) or ["⟳"]
                spinner.setText(frames[0])
                if tip:
                    spinner.setToolTip(tip)
                    self.scan_label.setToolTip(tip)
                try:
                    spinner.setVisible(True)
                except RuntimeError:
                    pass
                if timer is not None and not timer.isActive():
                    try:
                        timer.start()
                    except RuntimeError:
                        pass
            else:
                if timer is not None:
                    try:
                        timer.stop()
                    except RuntimeError:
                        pass
                spinner.setText("")
                spinner.setToolTip("")
        except RuntimeError:
            pass

    def _scan_summary_text(self, movies: int, series: int, partial: bool = False) -> str:
        """Resumen persistente del último escaneo (solo conteos).

        ``series`` es número de SERIES (shows, p. ej. 13), no de
        capítulos. El detalle de episodios va en el tooltip
        (ver ``_series_tooltip``).
        """
        base = (
            f"{movies} película{'s' if movies != 1 else ''} · "
            f"{series} serie{'s' if series != 1 else ''}"
        )
        if partial:
            return f"⚠ Escaneo parcial: {base}"
        return base

    @staticmethod
    def _series_tooltip(shows: int, episodes: int, note: str = "") -> str:
        """Detalle para el tooltip: capítulos agrupados en series."""
        if shows > 0:
            tip = f"{episodes} episodio{'s' if episodes != 1 else ''} en {shows} serie{'s' if shows != 1 else ''}"
        else:
            tip = ""
        if note:
            tip = f"{tip} ({note})" if tip else note
        return tip

    def _on_scan_completed(
        self,
        error: str | None,
        mode: str,
    ) -> None:
        # Los resultados viajan por atributo del hilo, no por la señal
        # (ver MediaScanThread): leer antes de encadenar el siguiente
        # escaneo, que sustituye self._scan_thread.
        if self._is_closing():
            try:
                self._is_scanning = False
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_scan.py:_on_scan_completed fallo ignorado: %r", exc)
            self._emit_scan_state()
            return
        thread = self._scan_thread
        results = getattr(thread, "results", None) if thread is not None else None
        if error is None and results is None:
            error = "Escaneo sin resultados (hilo interrumpido)."

        # Aviso parcial: conserva resultados válidos (prefijo PARTIAL_PREFIX).
        partial_note: str | None = None
        if isinstance(error, str) and error.startswith(PARTIAL_PREFIX):
            partial_note = error[len(PARTIAL_PREFIX):].strip() or "algunas carpetas no se pudieron leer"
            error = None

        # Error en fase de descargas: no aborta la biblioteca; se anota
        # y se continúa con la siguiente carpeta (o se finaliza).
        if error and mode == "downloads":
            note = str(error).strip() or "no se pudo leer una carpeta de descargas"
            pending = getattr(self, "_pending_partial", None)
            self._pending_partial = f"{pending}; {note}" if pending else note
            queue = list(getattr(self, "_scan_queue", None) or [])
            if queue:
                next_folder, next_mode = queue[0]
                self._scan_queue = queue[1:]
                try:
                    self.scan_label.setText("Descargas parciales… continuando…")
                except RuntimeError:
                    pass
                self._scan_one(next_folder, next_mode)
                return
            # Sin más fases: finaliza con lo acumulado hasta ahora.
            error = None
            partial_note = None

        # Handle errors
        if error:
            logger.warning(
                "ui/ocio_scan.py:escaneo de biblioteca fallido (mode=%s): %s",
                mode,
                error,
            )
            self.progress_bar.setVisible(False)
            self.progress_label.setText("")
            self._set_scan_spinning(False)
            try:
                self.scan_label.setText(f"No se pudo escanear: {error}")
                self._btn_scan_retry.setVisible(True)
            except RuntimeError:
                pass
            self.btn_scan.setEnabled(True)
            self.btn_scan.setText("🔄 Escanear bibliotecas")
            self._is_scanning = False
            self._pending_partial = None
            # En fallo se conserva lo ya conocido: las series son shows,
            # no capítulos (ver _shows_count).
            self._last_scan = {
                "movies": getattr(self, "_scan_movies_seen", 0),
                "series": self._shows_count(),
                "episodes": len(getattr(self, "_series_episodes", None) or []),
                "at": datetime.now().isoformat(timespec="seconds"),
                "error": str(error),
                "partial": False,
                "note": "",
            }
            self._emit_scan_state()
            return

        movies: list[dict[str, Any]] = results[0] if results else []
        series: list[dict[str, Any]] = results[1] if results else []
        self._scan_movies_seen = getattr(self, "_scan_movies_seen", 0) + (len(movies) if mode in ("movies", "both") else 0)
        self._scan_series_seen = getattr(self, "_scan_series_seen", 0) + (len(series) if mode in ("series", "both") else 0)

        # H6: la vista solo se actualiza con resultados en mano. Éxito
        # completo: reemplazo (lo eliminado desaparece). Parcial: fusión
        # sin duplicados (lo anterior no comprobado se conserva). Las
        # películas y las series nunca se mezclan: cada fase toca su grid.
        movies_partial = partial_note is not None
        if mode in ("movies", "both"):
            if movies_partial:
                self.movies_grid.add_items(movies)
            else:
                self.movies_grid.set_items(movies)
        series_pending = getattr(self, "_pending_partial", None)
        if mode in ("series", "both"):
            if partial_note is None and not series_pending:
                self._series_episodes = list(series)
            else:
                for item in series:
                    if item not in self._series_episodes:
                        self._series_episodes.append(item)
            self._refresh_series_grid()
        if mode == "downloads":
            combined = list(movies) + list(series)
            # Solo cine/series: fuera vídeos de juegos, samples y trailers.
            try:
                from core.downloads_service import is_excluded_download

                roots = [getattr(self, "_scan_current_folder", None) or ""]
                combined = [
                    item for item in combined
                    if not (
                        isinstance(item, dict)
                        and is_excluded_download(item.get("path") or "", roots)
                    )
                ]
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_scan.py:_on_scan_completed fallo ignorado: %r", exc)
            for item in combined:
                if isinstance(item, dict):
                    item["source"] = "downloads"
            self._scan_downloads_seen = getattr(self, "_scan_downloads_seen", 0) + len(combined)
            if partial_note is None and not series_pending:
                if not getattr(self, "_scan_downloads_accumulating", False):
                    # Primera fase de descargas sin aviso: reemplazo.
                    self._scan_downloads_accumulating = True
                    self._downloads_items = list(combined)
                else:
                    for item in combined:
                        if item not in self._downloads_items:
                            self._downloads_items.append(item)
            else:
                self._scan_downloads_accumulating = True
                for item in combined:
                    if item not in self._downloads_items:
                        self._downloads_items.append(item)

        # Fases encadenadas (cola): películas → series → descargas.
        queue = list(getattr(self, "_scan_queue", None) or [])
        if queue:
            if partial_note:
                self._pending_partial = partial_note
            next_folder, next_mode = queue[0]
            self._scan_queue = queue[1:]
            try:
                if next_mode == "downloads":
                    self.scan_label.setText("Biblioteca lista… escaneando descargas…")
                    self._set_scan_spinning(True, tip="Escaneando descargas…")
                elif mode == "movies":
                    self.scan_label.setText("Películas listas… escaneando series…")
                    self._set_scan_spinning(True, tip="Escaneando series…")
            except RuntimeError:
                pass
            # Refresh incremental: el Inicio/«Continuar viendo» refleja
            # esta fase ya, sin esperar al final de la cadena (antes
            # todo aparecía de golpe al terminar la última fase). Lo
            # no escaneado aún conserva lo anterior (H6): películas ya
            # están en movies_grid y las series anteriores siguen en
            # _series_episodes hasta que llegue su fase.
            try:
                self._refresh_home()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/ocio_scan.py:_on_scan_completed fallo ignorado: %r", exc)
            self._emit_scan_state()
            self._scan_one(next_folder, next_mode)
            return
        try:
            self._scan_downloads_accumulating = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_on_scan_completed fallo ignorado: %r", exc)

        # Scan completed: reset UI state, keep persistent summary (F2).
        # ``total_series`` son SERIES (shows agrupados, p. ej. 13), no
        # capítulos: el escáner devuelve un dict por episodio.
        notes = []
        if getattr(self, "_pending_partial", None):
            notes.append(self._pending_partial)
            self._pending_partial = None
        if partial_note:
            notes.append(partial_note)
        combined_note = "; ".join(n for n in notes if n)
        is_partial = bool(combined_note)
        total_movies = getattr(self, "_scan_movies_seen", 0)
        total_episodes = len(getattr(self, "_series_episodes", None) or [])
        total_shows = self._shows_count()
        total_downloads = len(getattr(self, "_downloads_items", None) or [])
        total_music = len(getattr(self, "_music_items", None) or [])
        try:
            text = self._scan_summary_text(total_movies, total_shows, is_partial)
            if total_downloads:
                text += f" · {total_downloads} descargada{'s' if total_downloads != 1 else ''}"
            if total_music:
                text += f" · 🎵 {total_music}"
            if is_partial and combined_note:
                text += f" ({combined_note})"
            self.scan_label.setText(text)
            self.scan_label.setToolTip(
                self._series_tooltip(total_shows, total_episodes, combined_note if is_partial else "")
            )
            self._btn_scan_retry.setVisible(is_partial)
        except RuntimeError:
            pass
        self.progress_bar.setVisible(False)
        self.progress_label.setText("")
        # No apagar el spinner si la música sigue escaneando en paralelo.
        try:
            _music_running = bool(
                getattr(self, "_music_thread", None) is not None
                and self._music_thread.isRunning()
            )
        except RuntimeError:
            _music_running = False
        if not _music_running:
            self._set_scan_spinning(False)
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("🔄 Escanear bibliotecas")
        self._is_scanning = False
        self._last_scan = {
            "movies": total_movies,
            "series": total_shows,
            "episodes": total_episodes,
            "at": datetime.now().isoformat(timespec="seconds"),
            "error": None,
            "partial": is_partial,
            "note": combined_note,
        }
        logger.info(
            "ui/ocio_scan.py:escaneo de biblioteca completado: %s películas, "
            "%s series (%s episodios)%s",
            total_movies,
            total_shows,
            total_episodes,
            f" [parcial: {combined_note}]" if is_partial else "",
        )
        # The library is now known: refresh history cards so series can
        # resolve posters and "next episode" actions.
        try:
            self._load_history()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/ocio_scan.py:_on_scan_completed fallo ignorado: %r", exc)
        self._emit_scan_state()
