"""Caché meteorológica con TTL + fetch asíncrono (sin bloquear la GUI).

Patrón de ``ui/drives_worker.py`` (``DrivesCache`` + thread one-shot
con guarda anti-duplicados) combinado con la persistencia de
``core/opencode_cache.py`` (fichero versionado, escritura atómica,
permisos 0600 y recuperación de corruptos con backup ``.corrupt-*``).

El trabajo de red (``weather_client.fetch_current``) corre siempre en
un QThread one-shot. La GUI solo recibe ``weather_ready(dict)`` /
``weather_failed(str)``. Ante un fallo se conservan los últimos datos
válidos (los posee el widget/MainWindow; la caché no los borra).

Fase 2 (auditoría 2026-12, oleada 3): movido desde
``core/weather_cache.py`` — wrapper Qt (QObject+QThread) puro sobre
``core.weather_client``; la persistencia atómica reutiliza helpers
de ``core`` sin acoplar el módulo a Qt en ``core/``.
"""

from __future__ import annotations

import logging

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QThread, Signal

from core.weather_client import (
    WeatherRateLimitError,
    fetch_current,
    validate_coords,
)

logger = logging.getLogger(__name__)
CACHE_VERSION = 2
CACHE_FILENAME = "weather_cache.json"

# Ante un 429 no se reintenta en bucle: pausa de 15 minutos.
RATE_LIMIT_BACKOFF_S = 15 * 60


def _default_path() -> Path:
    from core.config import DATA_DIR

    return Path(DATA_DIR) / CACHE_FILENAME


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class WeatherFetchThread(QThread):
    """One-shot: una consulta Open-Meteo y termina."""

    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        latitude: float,
        longitude: float,
        place_name: str = "",
        opener: Callable | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._lat = latitude
        self._lon = longitude
        self._place = place_name
        self._opener = opener

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            snapshot = fetch_current(
                self._lat, self._lon, place_name=self._place,
                opener=self._opener,
            )
            payload = snapshot.to_dict()
        except WeatherRateLimitError as exc:
            try:
                self.failed.emit(f"RATE_LIMIT:{exc}")
            except RuntimeError:
                pass
            return
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:run fallo ignorado: %r", exc)
            try:
                self.failed.emit(str(exc) or "No se pudo obtener el pronóstico.")
            except RuntimeError:
                pass
            return
        try:
            self.finished_ok.emit(payload)
        except RuntimeError:
            pass


class WeatherCache(QObject):
    """Caché TTL en memoria + disco con guarda anti-duplicados.

    Emite ``weather_ready(dict)`` tanto desde caché como desde el worker,
    y ``weather_failed(str)`` ante fallo. ``request()`` sin ubicación
    válida no emite nada y retorna ``False`` (el llamante muestra el
    estado «sin ubicación» sin pedir red).
    """

    weather_ready = Signal(dict)
    weather_failed = Signal(str)

    def __init__(
        self,
        ttl_s: float = 30 * 60,
        path: Path | str | None = None,
        parent: QObject | None = None,
        opener: Callable | None = None,
    ) -> None:
        super().__init__(parent)
        self._ttl = max(60.0, float(ttl_s))
        self._path = Path(path) if path is not None else _default_path()
        self._opener = opener
        self._lat: float | None = None
        self._lon: float | None = None
        self._place = ""
        self._snapshot: dict | None = None
        self._snapshot_at = 0.0
        self._fetching = False
        self._thread: WeatherFetchThread | None = None
        self._backoff_until = 0.0
        # Generación anti-zombis: cada abandon()/cambio de ubicación la
        # incrementa y los resultados de hilos de otra generación se ignoran.
        self._generation = 0

    # ------------------------------------------------------------------
    # Ubicación
    # ------------------------------------------------------------------
    @property
    def has_location(self) -> bool:
        return self._lat is not None and self._lon is not None

    def set_location(self, latitude: Any, longitude: Any, place_name: str = "") -> bool:
        """Fija la ubicación (validada). Retorna False si es inválida.

        Un cambio de coordenadas invalida la caché en memoria (los datos
        anteriores serían de otro lugar). El disco se filtra por
        coordenadas al leer, así que no hace falta borrarlo.
        """
        try:
            lat, lon = validate_coords(latitude, longitude)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:set_location fallo ignorado: %r", exc)
            return False
        changed = (lat != self._lat) or (lon != self._lon)
        self._lat = lat
        self._lon = lon
        self._place = str(place_name or "")
        if changed:
            self._snapshot = None
            self._snapshot_at = 0.0
            self._generation += 1
        return True

    def clear_location(self) -> None:
        self._lat = None
        self._lon = None
        self._place = ""
        self._snapshot = None
        self._snapshot_at = 0.0
        self._generation += 1

    def abandon(self) -> None:
        """Abandona el fetch en curso: sus señales se ignorarán.

        El hilo one-shot termina solo (petición corta con timeout); aquí
        solo se invalida su generación y se libera la guarda para que un
        futuro ``request()`` no quede bloqueado. Nunca lanza.
        """
        try:
            self._generation += 1
            self._fetching = False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:abandon fallo ignorado: %r", exc)

    def set_ttl(self, ttl_s: float) -> None:
        try:
            self._ttl = max(60.0, float(ttl_s))
        except (TypeError, ValueError):
            pass

    @property
    def is_fetching(self) -> bool:
        return self._fetching

    # ------------------------------------------------------------------
    # Caché
    # ------------------------------------------------------------------
    def cached(self) -> dict | None:
        """Snapshot en memoria si está dentro del TTL, o ``None``."""
        if self._snapshot is None:
            return None
        if time.monotonic() - self._snapshot_at > self._ttl:
            return None
        try:
            return dict(self._snapshot)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:cached fallo ignorado: %r", exc)
            return None

    def last_snapshot(self) -> dict | None:
        """Últimos datos válidos aunque el TTL haya vencido (o None)."""
        try:
            return dict(self._snapshot) if isinstance(self._snapshot, dict) else None
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:last_snapshot fallo ignorado: %r", exc)
            return None

    def last_age_s(self) -> float | None:
        """Segundos desde el último dato válido (o None si no hay)."""
        try:
            if not isinstance(self._snapshot, dict):
                return None
            return max(0.0, time.monotonic() - self._snapshot_at)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:last_age_s fallo ignorado: %r", exc)
            return None

    def request(self, force: bool = False) -> bool:
        """Pide datos: sirve caché o lanza un fetch (sin duplicar).

        Retorna True si se sirvió caché o se lanzó un fetch; False si no
        hay ubicación, hay backoff por 429 o ya hay un fetch en curso.
        Nunca hace red en el hilo llamante.
        """
        if not self.has_location:
            return False
        if self._fetching:
            return False
        if time.monotonic() < self._backoff_until and not force:
            return False
        if not force:
            hit = self.cached()
            if hit is not None:
                try:
                    self.weather_ready.emit(hit)
                except RuntimeError:
                    pass
                return True
            disk = self._read_disk_if_fresh()
            if disk is not None:
                self._snapshot = disk
                self._snapshot_at = time.monotonic()
                try:
                    self.weather_ready.emit(dict(disk))
                except RuntimeError:
                    pass
                return True
            # Esquema antiguo: no evita la consulta, pero sus datos se
            # conservan para pintar mientras llega la actualización.
            legacy = self._read_disk_legacy()
            if legacy is not None:
                self._snapshot = legacy
                self._snapshot_at = time.monotonic()
                try:
                    self.weather_ready.emit(dict(legacy))
                except RuntimeError:
                    pass
                # Sin return: cae al fetch en segundo plano.
        self._start_fetch()
        return True

    def invalidate(self) -> None:
        """Descarta la caché en memoria (p. ej. tras cambiar de localidad)."""
        self._snapshot = None
        self._snapshot_at = 0.0

    # ------------------------------------------------------------------
    # Disco (atómico, 0600, con backup de corruptos)
    # ------------------------------------------------------------------
    def _backup_corrupt(self) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = self._path.with_name(f"{self._path.name}.corrupt-{stamp}")
        try:
            os.replace(self._path, backup)
            try:
                from core.platform_utils import is_windows

                if not is_windows():
                    os.chmod(backup, 0o600)
            except OSError:
                pass
        except OSError:
            pass

    def _read_disk_if_fresh(self) -> dict | None:
        try:
            if not self._path.is_file() or self._path.is_symlink():
                return None
        except OSError:
            return None
        try:
            raw = self._path.read_bytes()
        except OSError:
            return None
        if not raw.strip():
            return None
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            try:
                self._backup_corrupt()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/weather_cache.py:_read_disk_if_fresh fallo ignorado: %r", exc)
            return None
        if not isinstance(document, dict):
            try:
                self._backup_corrupt()
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("ui/weather_cache.py:_read_disk_if_fresh fallo ignorado: %r", exc)
            return None
        try:
            version = int(document.get("version") or 0)
        except (TypeError, ValueError):
            version = 0
        if version != CACHE_VERSION:
            # Esquema antiguo: obsoleto, no evita una nueva consulta
            # (lo gestiona ``_read_disk_legacy`` sin borrar nada).
            return None
        try:
            fetched_epoch = float(document.get("fetched_epoch") or 0)
        except (TypeError, ValueError):
            return None
        if fetched_epoch <= 0 or (time.time() - fetched_epoch) > self._ttl:
            return None
        snapshot = document.get("snapshot")
        if not isinstance(snapshot, dict):
            return None
        _raw_lat = document.get("latitude")
        _raw_lon = document.get("longitude")
        if _raw_lat is None or _raw_lon is None:
            return None
        try:
            doc_lat = float(_raw_lat)
            doc_lon = float(_raw_lon)
        except (TypeError, ValueError):
            return None
        if self.has_location and (
            abs(doc_lat - float(self._lat)) > 1e-6  # type: ignore[arg-type]
            or abs(doc_lon - float(self._lon)) > 1e-6  # type: ignore[arg-type]
        ):
            return None
        try:
            from core.weather_client import WeatherSnapshot

            WeatherSnapshot.from_dict(snapshot)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_read_disk_if_fresh fallo ignorado: %r", exc)
            return None
        return dict(snapshot)

    def _read_disk_legacy(self) -> dict | None:
        """Lee un snapshot de esquema antiguo para seguir mostrándolo.

        Solo documentos con ``version`` distinta de ``CACHE_VERSION``,
        coordenadas coincidentes y snapshot válido. Ignora el TTL: lo
        obsoleto siempre provoca una actualización (el llamante lanza
        el fetch tras emitir estos datos). No borra el archivo: el
        próximo fetch correcto lo sobrescribe con el esquema actual.
        Nunca lanza.
        """
        try:
            if not self._path.is_file() or self._path.is_symlink():
                return None
        except OSError:
            return None
        try:
            raw = self._path.read_bytes()
        except OSError:
            return None
        if not raw.strip():
            return None
        try:
            document = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        if not isinstance(document, dict):
            return None
        try:
            version = int(document.get("version") or 0)
        except (TypeError, ValueError):
            version = 0
        if version == CACHE_VERSION:
            return None
        snapshot = document.get("snapshot")
        if not isinstance(snapshot, dict):
            return None
        _raw_lat = document.get("latitude")
        _raw_lon = document.get("longitude")
        if _raw_lat is None or _raw_lon is None:
            return None
        try:
            doc_lat = float(_raw_lat)
            doc_lon = float(_raw_lon)
        except (TypeError, ValueError):
            return None
        if self.has_location and (
            abs(doc_lat - float(self._lat)) > 1e-6  # type: ignore[arg-type]
            or abs(doc_lon - float(self._lon)) > 1e-6  # type: ignore[arg-type]
        ):
            return None
        try:
            from core.weather_client import WeatherSnapshot

            WeatherSnapshot.from_dict(snapshot)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_read_disk_legacy fallo ignorado: %r", exc)
            return None
        return dict(snapshot)

    def _write_disk(self, snapshot: dict) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError:
            return
        try:
            from core.platform_utils import is_windows

            windows = is_windows()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_write_disk fallo ignorado: %r", exc)
            windows = False
        if not windows:
            try:
                os.chmod(self._path.parent, 0o700)
            except OSError:
                pass
        document = {
            "version": CACHE_VERSION,
            "snapshot": dict(snapshot),
            "fetched_epoch": time.time(),
            "fetched_at": _now_iso(),
            "place_name": self._place,
            "latitude": self._lat,
            "longitude": self._lon,
        }
        try:
            payload = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode(
                "utf-8"
            )
        except (TypeError, ValueError):
            return
        try:
            fd, tmp_str = tempfile.mkstemp(
                prefix=f".{self._path.name}.", suffix=".tmp",
                dir=str(self._path.parent),
            )
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    try:
                        os.fsync(handle.fileno())
                    except OSError:
                        pass
                if not windows:
                    try:
                        os.chmod(tmp_str, 0o600)
                    except OSError:
                        pass
                os.replace(tmp_str, self._path)
                if not windows:
                    try:
                        os.chmod(self._path, 0o600)
                    except OSError:
                        pass
            finally:
                try:
                    if os.path.exists(tmp_str):
                        os.unlink(tmp_str)
                except OSError:
                    pass
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Fetch
    # ------------------------------------------------------------------
    def _start_fetch(self) -> None:
        if self._fetching or not self.has_location:
            return
        if self._lat is None or self._lon is None:
            return
        generation = self._generation
        thread = WeatherFetchThread(
            self._lat, self._lon, self._place, opener=self._opener, parent=self
        )
        try:
            thread.finished_ok.connect(
                lambda payload, gen=generation: self._on_ok(payload, gen)
            )
            thread.failed.connect(
                lambda message, gen=generation: self._on_failed(message, gen)
            )
            thread.finished.connect(self._on_finished)
        except (RuntimeError, TypeError):
            pass
        self._thread = thread
        self._fetching = True
        thread.start()

    def _on_ok(self, payload: dict, generation: int | None = None) -> None:
        try:
            if generation is not None and generation != self._generation:
                return  # fetch abandonado (p. ej. se desactivó la función)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_on_ok fallo ignorado: %r", exc)
        try:
            data = dict(payload) if isinstance(payload, dict) else {}
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_on_ok fallo ignorado: %r", exc)
            data = {}
        if not data:
            return
        self._snapshot = data
        self._snapshot_at = time.monotonic()
        try:
            self._write_disk(data)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_on_ok fallo ignorado: %r", exc)
        try:
            self.weather_ready.emit(dict(data))
        except RuntimeError:
            pass

    def _on_failed(self, message: str, generation: int | None = None) -> None:
        try:
            if generation is not None and generation != self._generation:
                return  # fetch abandonado (p. ej. se desactivó la función)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("ui/weather_cache.py:_on_failed fallo ignorado: %r", exc)
        text = str(message or "").strip() or "No se pudo obtener el pronóstico."
        if text.startswith("RATE_LIMIT:"):
            self._backoff_until = time.monotonic() + RATE_LIMIT_BACKOFF_S
            text = "Límite de consultas excedido. Se reintentará más tarde."
        try:
            self.weather_failed.emit(text)
        except RuntimeError:
            pass

    def _on_finished(self) -> None:
        self._fetching = False
        thread, self._thread = self._thread, None
        if thread is not None:
            try:
                thread.deleteLater()
            except RuntimeError:
                pass

    def shutdown(self, timeout_ms: int = 5000) -> None:
        """Espera al fetch en curso (llamar desde MainWindow.shutdown).

        Si el hilo no termina en ``timeout_ms`` NO se suelta la
        referencia: sigue siendo hijo de la caché y su señal
        ``finished`` liberará el objeto vía ``_on_finished`` al
        terminar de verdad (sin ``deleteLater`` perdido ni emisiones
        tardías: los resultados se desconectan).
        """
        thread = self._thread
        if thread is None:
            self._fetching = False
            return
        stopped = True
        try:
            stopped = not thread.isRunning() or bool(thread.wait(timeout_ms))
        except RuntimeError:
            stopped = True  # ya destruido
        if stopped:
            self._fetching = False
            self._thread = None
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
            return
        for signal in (thread.finished_ok, thread.failed):
            try:
                signal.disconnect()
            except (RuntimeError, TypeError):
                pass
