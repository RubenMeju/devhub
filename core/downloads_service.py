"""Copiado de archivos desde Descargadas a la biblioteca (Ocio).

Puro y testeable sin Qt: resuelve un destino único (``nombre (1).ext``)
y copia con ``shutil.copy2`` conservando metadatos (nunca sobrescribe:
ante colisión genera un nombre libre). ``move_to_library`` mueve con la
misma política de nombres.

Además filtra lo que no es cine/series (``is_excluded_download``):
vídeos de juegos, samples, trailers y extras sueltos que suelen
acompañar a las descargas.
"""

from __future__ import annotations

import logging

import os
import re
import shutil
import tempfile
from pathlib import Path
from collections.abc import Sequence
from typing import Any


logger = logging.getLogger(__name__)


class DownloadsError(Exception):
    """Error público de copiado (mensaje apto para mostrar al usuario)."""


class CopyCancelled(DownloadsError):
    """Copia interrumpida por cancelación cooperativa."""


# Sufijos de descargas incompletas (eMule, gestores): nunca se ofrecen ni copian.
INCOMPLETE_SUFFIXES = (".part", ".tmp", ".!ut", ".bc!")


def is_incomplete_download(name: str) -> bool:
    """True si el nombre indica descarga incompleta."""
    try:
        low = str(name).lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:is_incomplete_download fallo ignorado: %r", exc)
        return False
    return low.endswith(INCOMPLETE_SUFFIXES)


# ----------------------------------------------------------------------
# Exclusiones de Descargadas: solo pelis y series
# ----------------------------------------------------------------------

# Carpetas de material auxiliar (scene): su contenido nunca es la obra.
_JUNK_DIR_NAMES = frozenset(
    {
        "sample",
        "samples",
        "trailer",
        "trailers",
        "extras",
        "featurettes",
        "proof",
        "proofs",
    }
)

# Carpetas que delatan volcado de juego (Nintendo Switch, updates, DLC):
# su contenido nunca es cine/series.
_GAME_DIR_NAMES = frozenset(
    {
        "romfs",
        "exefs",
        "updates",
        "update",
        "dlc",
        "dlcs",
    }
)

# Marcadores sueltos de sample/trailer/extras en el nombre del archivo.
# Solo valen como primer o último token: «Trailer Park Boys» (token
# intermedio) debe sobrevivir.
_JUNK_FILE_TOKENS = frozenset(
    {
        "sample",
        "samples",
        "trailer",
        "trailers",
        "teaser",
        "teasers",
        "extra",
        "extras",
        "featurette",
        "featurettes",
        "proof",
    }
)

# Grupos de scene de juegos: el nombre ya dice que no es cine.
# Los largos y distintivos valen como token suelto en cualquier posición;
# los cortos solo en posición de grupo (final tras separador o entre
# corchetes/paréntesis) para no cazar títulos («Gog», «Plaza», …).
_GAME_GROUPS_LONG = (
    "skidrow",
    "codex",
    "reloaded",
    "prophet",
    "hoodlum",
    "tenoke",
    "runez",
    "empress",
    "steampunks",
    "fitgirl",
    "elamigos",
    "razor1911",
    "tinyiso",
    "corepack",
    "anadius",
    "masquerade",
    "postmortem",
    "unleashed",
    "decepticon",
    "vitality",
    "0xdeadc0de",
)
_GAME_GROUPS_SHORT = ("flt", "cpy", "gog", "doge", "dodi", "kaos", "xatab", "plaza", "voksi")
_GAME_GROUPS_LONG_RE = re.compile(
    r"(?<![a-z0-9])(" + "|".join(_GAME_GROUPS_LONG) + r")(?![a-z0-9])"
)
_GAME_GROUPS_SHORT_RE = re.compile(
    r"(?:^|[\s._\-\[\]()]+)(" + "|".join(_GAME_GROUPS_SHORT) + r")(?:$|[\s._\-\[\]()]+)",
    re.IGNORECASE,
)
# Marcadores de contenido de juego: solo como sufijo («Game + Update»,
# «Game [DLC]») o entre corchetes, nunca a mitad de título.
_GAME_MARKERS = ("update", "updates", "dlc", "dlcs", "addon", "addons", "crack", "crackfix")
_GAME_MARKERS_RE = re.compile(
    r"(?:[\s._\-]+\(?(" + "|".join(_GAME_MARKERS) + r")\)?(?:[\s._\-]*\d*)?$"
    r"|\[(" + "|".join(_GAME_MARKERS) + r")[^\]]*\])",
    re.IGNORECASE,
)

# Vídeos guía/tutorial de juegos («GuidePunch.webm», «TutorialJump»):
# nombre pegado en camelCase tras guide/tutorial. Un título real nunca
# viene así pegado («Guide Dog» lleva espacio y sobrevive).
_GUIDE_CAMEL_RE = re.compile(r"^guides?[A-Z0-9]|^tutorial[A-Z0-9]", re.IGNORECASE)

# Artefactos de instalación de juegos en carpetas hermanas.
_GAME_SIBLING_PATTERNS = ("setup.exe", "unins000.exe")
_GAME_SIBLING_PREFIXES = ("setup_", "unins0")


def _split_tokens(stem: str) -> list[str]:
    try:
        return [t for t in re.split(r"[\s._\-–—\[\]()]+", str(stem).lower()) if t]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_split_tokens fallo ignorado: %r", exc)
        return []


def _looks_like_release(text: str) -> bool:
    """True si el texto parece nombre de release (año o marca técnica)."""
    try:
        low = str(text).lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_looks_like_release fallo ignorado: %r", exc)
        return False
    if re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", low):
        return True
    return bool(
        re.search(
            r"(?<![a-z0-9])(?:1080p?|720p?|2160p?|4k|x264|x265|h264|h265|hevc|"
            r"bluray|brrip|bdrip|web[\-]?dl|web[\-]?rip|hdtv|dvdrip|"
            r"aac|ac3|eac3|dts|multi|castellano|spanish|subs?)(?![a-z0-9])",
            low,
        )
    )


def _has_game_artifacts(directory: Path) -> bool:
    """True si la carpeta contiene instaladores típicos de juegos."""
    try:
        names = [p.name.lower() for p in directory.iterdir()]
    except OSError:
        return False
    for name in names:
        if name in _GAME_SIBLING_PATTERNS:
            return True
        if name.startswith(_GAME_SIBLING_PREFIXES) and (
            name.endswith(".exe") or name.endswith(".bin")
        ):
            return True
    return False


def _is_junk_stem(stem: str) -> bool:
    """Sample/trailer/extras sueltos por posición de token (nunca intermedio)."""
    try:
        raw = str(stem)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_is_junk_stem fallo ignorado: %r", exc)
        return False
    # Guías de juegos pegadas («GuidePunch», «TutorialJump»).
    try:
        if _GUIDE_CAMEL_RE.match(raw):
            return True
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_is_junk_stem fallo ignorado: %r", exc)
    tokens = _split_tokens(raw)
    if not tokens:
        return False
    first, last = tokens[0], tokens[-1]
    if last in _JUNK_FILE_TOKENS:
        return True
    if first in _JUNK_FILE_TOKENS:
        if len(tokens) > 1:
            # «sample-film-1080p» sí; «Trailer Park Boys S01E01» no: el resto
            # debe parecer release (año o marca técnica).
            return _looks_like_release(raw)
        return True
    if first == "guide":
        # Tutoriales de juegos («Guide Punch», «Guide Throw»): solo si el
        # resto NO parece release. «Guide.1965.BluRay» (la peli) sobrevive.
        if len(tokens) == 1:
            return True
        return not _looks_like_release(raw)
    return False


def _has_game_tag(text: str) -> bool:
    try:
        low = str(text).lower()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_has_game_tag fallo ignorado: %r", exc)
        return False
    if _GAME_GROUPS_LONG_RE.search(low):
        return True
    if _GAME_GROUPS_SHORT_RE.search(str(text)):
        return True
    return bool(_GAME_MARKERS_RE.search(str(text)))


def is_excluded_download(path: str | Path, roots: Sequence[str | Path] | None = None) -> bool:
    """True si el archivo no debe aparecer en Descargadas.

    Excluye vídeos de juegos (por grupo de scene, por instaladores
    hermanos o por marcadores update/DLC), samples, trailers y extras
    sueltos. ``roots`` limita la búsqueda de instaladores hermanos a
    la carpeta de descarga (sin ella no se comprueban hermanos para
    no criminalizar la propia raíz).
    """
    try:
        video = Path(str(path))
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:is_excluded_download fallo ignorado: %r", exc)
        return True
    name = video.name
    if is_incomplete_download(name):
        return True
    stem = video.stem
    if _is_junk_stem(stem):
        return True
    if _has_game_tag(stem):
        return True
    try:
        parts = list(video.parent.parts)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:is_excluded_download fallo ignorado: %r", exc)
        parts = []
    # Componentes de carpeta: grupo de juego o carpeta auxiliar exacta.
    # Sin raíces conocidas solo se mira el contexto cercano (3 niveles)
    # para no criminalizar rutas del sistema.
    start = max(0, len(parts) - 3)
    if roots:
        try:
            resolved_roots = [os.path.realpath(str(r)) for r in roots]
            real_parent = os.path.realpath(str(video.parent))
            for root in resolved_roots:
                if real_parent == root or real_parent.startswith(root + os.sep):
                    try:
                        rel = os.path.relpath(real_parent, root)
                    except ValueError:
                        continue
                    depth = 0 if rel == "." else len(rel.split(os.sep))
                    start = len(parts) - depth
                    break
            else:
                return False
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:is_excluded_download fallo ignorado: %r", exc)
            return False
    for component in parts[start:]:
        try:
            low = str(component).lower()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:is_excluded_download fallo ignorado: %r", exc)
            continue
        if low in _JUNK_DIR_NAMES or low in _GAME_DIR_NAMES:
            return True
        if _has_game_tag(component):
            return True
    # Instaladores hermanos: señal fuerte de que es un juego (máx. 3 niveles).
    if roots:
        try:
            current = video.parent
            for _ in range(3):
                real_current = os.path.realpath(str(current))
                if not any(
                    real_current == r or real_current.startswith(r + os.sep) for r in resolved_roots
                ):
                    break
                if real_current in resolved_roots:
                    break
                if _has_game_artifacts(current):
                    return True
                parent = current.parent
                if parent == current:
                    break
                current = parent
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:is_excluded_download fallo ignorado: %r", exc)
    return False


def resolve_unique_dest(dest_dir: Path, filename: str) -> Path:
    """Ruta libre dentro de ``dest_dir`` sin sobrescribir.

    ``video.mkv`` ocupado -> ``video (1).mkv``, ``video (2).mkv``, …
    """
    base = dest_dir / filename
    if not base.exists():
        return base
    stem = base.stem
    suffix = base.suffix
    for index in range(1, 10000):
        candidate = dest_dir / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise DownloadsError("No se encontró un nombre libre en el destino.")


# ----------------------------------------------------------------------
# Serie completa: Serie/T1, T2… + borrado seguro de originales
# ----------------------------------------------------------------------

_ILLEGAL_NAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_folder_name(name: str, fallback: str = "Sin título") -> str:
    """Nombre apto como carpeta (sin caracteres ilegales ni puntos finales)."""
    try:
        text = re.sub(r"\s+", " ", str(name or "")).strip().strip(".")
        text = _ILLEGAL_NAME_CHARS_RE.sub("", text).strip()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:sanitize_folder_name fallo ignorado: %r", exc)
        text = ""
    if not text:
        return fallback
    return text[:120]


def plan_series_copy(show_title: str, episodes: list[dict]) -> tuple[str, list[tuple[str, str]]]:
    """Planifica la copia de una serie: ``(carpeta_serie, [(origen, relativo)])``.

    ``relativo`` tiene forma ``Serie/T1/archivo.mkv`` (temporada sin
    número -> T1). No toca disco; el llamante ejecuta con
    :func:`copy_series_to_library`.
    """
    safe_show = sanitize_folder_name(show_title)
    planned: list[tuple[str, str]] = []
    for ep in episodes or []:
        if not isinstance(ep, dict):
            continue
        src = str(ep.get("path") or "")
        if not src:
            continue
        try:
            season = int(ep.get("season") or 1)
        except (TypeError, ValueError):
            season = 1
        if season < 0:
            season = 1
        filename = Path(src).name
        planned.append((src, f"{safe_show}/T{season}/{filename}"))
    # Orden estable: por temporada y nombre.
    planned.sort(key=lambda pair: (pair[1].lower(), pair[0].lower()))
    return safe_show, planned


def _is_cancelled(is_cancelled: Any) -> bool:
    try:
        return bool(callable(is_cancelled) and is_cancelled())
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_is_cancelled fallo ignorado: %r", exc)
        return False


def _copy_file_cancellable(
    source: Path,
    dest: Path,
    *,
    is_cancelled: Any = None,
    on_progress: Any = None,
    chunk_size: int = 1024 * 1024,
) -> Path:
    """Copia por bloques a un temporal y publica con ``os.replace``.

    Ante cancelación o error elimina el temporal: nunca deja un destino
    parcial ni sobrescribe uno existente.
    """
    if _is_cancelled(is_cancelled):
        raise CopyCancelled("Copia cancelada.")
    temp_name: str | None = None
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{dest.name}.",
            suffix=".part",
            dir=str(dest.parent),
        )
        try:
            total = source.stat().st_size
        except OSError:
            total = 0
        done = 0
        with os.fdopen(fd, "wb") as out_f, open(source, "rb") as in_f:
            while True:
                if _is_cancelled(is_cancelled):
                    raise CopyCancelled("Copia cancelada.")
                chunk = in_f.read(max(1, int(chunk_size)))
                if not chunk:
                    break
                out_f.write(chunk)
                done += len(chunk)
                if callable(on_progress):
                    try:
                        on_progress(done, total)
                    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                        logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
            out_f.flush()
            try:
                os.fsync(out_f.fileno())
            except OSError:
                pass
        if _is_cancelled(is_cancelled):
            raise CopyCancelled("Copia cancelada.")
        try:
            shutil.copystat(str(source), temp_name)
        except OSError:
            pass
        if _is_cancelled(is_cancelled):
            raise CopyCancelled("Copia cancelada.")
        if dest.exists():
            raise OSError("El destino ya existe.")
        os.replace(temp_name, dest)
        temp_name = None
        return dest
    finally:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def copy_series_to_library(
    show_title: str,
    episodes: list[dict],
    series_root: str | Path,
    on_progress: Any = None,
    is_cancelled: Any = None,
) -> dict:
    """Copia los episodios a ``<series_root>/<Serie>/T<n>/``.

    ``on_progress(index, total, name)`` y ``is_cancelled()`` son
    opcionales (hilo de la UI). Retorna ``{"copied": [(origen,
    destino)], "errors": [...], "dest_show_dir": str}``. Nunca mueve ni
    sobrescribe (``(1)`` ante colisión). Lanza :class:`DownloadsError`
    si no hay nada que copiar. Ante cancelación retorna lo copiado
    hasta el momento con ``"cancelled": True``.
    """
    try:
        root = Path(str(series_root)).expanduser()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
        raise DownloadsError("La carpeta de series no es válida.")
    safe_show, planned = plan_series_copy(show_title, episodes)
    if not planned:
        raise DownloadsError("No hay episodios para copiar.")
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise DownloadsError("No se pudo crear la carpeta de series.")
    if not root.is_dir():
        raise DownloadsError("El destino no es una carpeta válida.")
    copied: list[tuple[str, str]] = []
    errors: list[str] = []
    cancelled = False
    total = len(planned)
    for index, (src, relative) in enumerate(planned, start=1):
        if _is_cancelled(is_cancelled):
            cancelled = True
            break
        try:
            if callable(on_progress):
                on_progress(index, total, Path(src).name)
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
        try:
            source = Path(src)
            if not source.is_file():
                errors.append(f"{source.name}: ya no existe o no es accesible.")
                continue
            if is_incomplete_download(source.name):
                errors.append(f"{source.name}: aún se está descargando.")
                continue
            dest_dir = root / Path(relative).parent
            try:
                dest_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                errors.append(f"{source.name}: no se pudo crear la carpeta de temporada.")
                continue
            dest = resolve_unique_dest(dest_dir, source.name)
            try:
                _copy_file_cancellable(
                    source,
                    dest,
                    is_cancelled=is_cancelled,
                )
            except CopyCancelled:
                cancelled = True
                break
            except OSError as exc:
                errors.append(f"{source.name}: {exc.strerror or exc}.")
                continue
            try:
                os.chmod(str(dest), 0o644)
            except OSError:
                pass
            copied.append((str(source), str(dest)))
        except DownloadsError as exc:
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
            errors.append(f"{src}: {exc}.")
    if not copied and not cancelled:
        raise DownloadsError(
            "No se pudo copiar ningún episodio." + (f" {errors[0]}" if errors else "")
        )
    return {
        "copied": copied,
        "errors": errors,
        "dest_show_dir": str(root / safe_show),
        "cancelled": cancelled,
    }


def _is_within(path: str, roots: list[str]) -> bool:
    """True si ``path`` está estrictamente dentro de alguna raíz."""
    try:
        real = os.path.realpath(path)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:_is_within fallo ignorado: %r", exc)
        return False
    for root in roots:
        try:
            if real == root or real.startswith(root + os.sep):
                return True
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:_is_within fallo ignorado: %r", exc)
            continue
    return False


def delete_copied_sources(
    src_paths: Sequence[str],
    roots: Sequence[str | Path],
    remove_empty_parents: bool = False,
) -> dict:
    """Borra originales ya copiados. Solo dentro de ``roots`` (seguro).

    Con ``remove_empty_parents`` también elimina las carpetas de origen
    que queden vacías, subiendo hasta (sin incluir) la raíz de descarga.
    Retorna ``{"deleted": [...], "removed_dirs": [...], "errors": [...]}``.
    """
    try:
        resolved_roots = [os.path.realpath(str(r)) for r in (roots or [])]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
        resolved_roots = []
    resolved_roots = [r for r in resolved_roots if r and r != os.path.realpath(os.sep)]
    deleted: list[str] = []
    errors: list[str] = []
    touched_dirs: list[str] = []
    for src in src_paths or []:
        try:
            real = os.path.realpath(str(src))
        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
            logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
            continue
        if not _is_within(real, resolved_roots):
            errors.append(f"{src}: fuera de las carpetas de descarga, se conserva.")
            continue
        try:
            if not os.path.isfile(real):
                continue
            os.remove(real)
            deleted.append(real)
            parent = os.path.dirname(real)
            if parent and parent not in touched_dirs:
                touched_dirs.append(parent)
        except OSError as exc:
            errors.append(f"{src}: {exc.strerror or exc}.")
    removed_dirs: list[str] = []
    if remove_empty_parents:
        for directory in sorted(set(touched_dirs), key=len, reverse=True):
            current = directory
            for _ in range(8):
                try:
                    real_current = os.path.realpath(current)
                except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                    logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
                    break
                if real_current in resolved_roots:
                    break
                if not _is_within(real_current, resolved_roots):
                    break
                try:
                    if os.path.isdir(real_current) and not os.listdir(real_current):
                        os.rmdir(real_current)
                        removed_dirs.append(real_current)
                    else:
                        break
                except OSError:
                    break
                parent = os.path.dirname(real_current)
                if not parent or parent == real_current:
                    break
                current = parent
    return {"deleted": deleted, "removed_dirs": removed_dirs, "errors": errors}


def copy_to_library(
    src: str | Path,
    dest_dir: str | Path,
    *,
    is_cancelled: Any = None,
    on_progress: Any = None,
) -> Path:
    """Copia ``src`` dentro de ``dest_dir``. Retorna la ruta final.

    Lanza :class:`DownloadsError` con mensaje público ante cualquier
    problema (origen ausente, destino inválido, mismo archivo, E/S).
    ``is_cancelled`` permite interrumpir la copia sin dejar parciales.
    """
    try:
        source = Path(str(src)).expanduser()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
        raise DownloadsError("El archivo de origen no es válido.")
    try:
        target_dir = Path(str(dest_dir)).expanduser()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/downloads_service.py:<módulo> fallo ignorado: %r", exc)
        raise DownloadsError("La carpeta de destino no es válida.")
    if not source.is_file():
        raise DownloadsError("El archivo ya no existe o no es accesible.")
    if is_incomplete_download(source.name):
        raise DownloadsError("El archivo aún se está descargando.")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        raise DownloadsError("No se pudo crear la carpeta de destino.")
    if not target_dir.is_dir():
        raise DownloadsError("El destino no es una carpeta válida.")
    try:
        if source.resolve() == (target_dir / source.name).resolve():
            raise DownloadsError("El archivo ya está en esa carpeta.")
    except DownloadsError:
        raise
    except OSError:
        pass
    # Misma carpeta (aunque el destino sea la propia descarga): evitar
    # duplicar «nombre (1).ext» junto al original.
    try:
        if source.parent.resolve() == target_dir.resolve():
            raise DownloadsError("El archivo ya está en esa carpeta.")
    except DownloadsError:
        raise
    except OSError:
        pass
    dest = resolve_unique_dest(target_dir, source.name)
    try:
        _copy_file_cancellable(
            source,
            dest,
            is_cancelled=is_cancelled,
            on_progress=on_progress,
        )
    except CopyCancelled:
        raise
    except OSError as exc:
        raise DownloadsError(f"No se pudo copiar el archivo: {exc.strerror or exc}.")
    return _finish_copied(dest)


def _finish_copied(dest: Path) -> Path:
    # copy2 puede crear el destino y fallar en metadatos en FS raros;
    # garantizar modo legible best-effort sin fallar la operación.
    try:
        os.chmod(str(dest), 0o644)
    except OSError:
        pass
    return dest


def _stage_for_move(source: Path, temp_path: Path, *, same_fs: bool) -> None:
    """Prepara ``temp_path`` con el contenido de ``source`` sin tocarlo.

    En el mismo FS un enlace duro es instantáneo y conserva inodo,
    permisos y mtime; si el FS no admite enlaces (FAT/red) cae a
    ``shutil.copy2``. Entre FS siempre copia. El origen NO se borra
    aquí: solo se borra tras publicar el destino con éxito.
    """
    if same_fs:
        try:
            os.link(str(source), str(temp_path))
            return
        except OSError:
            pass
    shutil.copy2(str(source), str(temp_path))


def move_to_library(src: str | Path, dest_dir: str | Path) -> Path:
    """Mueve ``src`` dentro de ``dest_dir`` (nombre único si colisiona).

    Equivalente a copiar y borrar el origen, con las mismas validaciones
    públicas que :func:`copy_to_library`. El contenido se prepara en un
    temporal oculto dentro de ``dest_dir`` (enlace duro si es el mismo
    sistema de archivos, copia si no) y solo se publica al final con
    nombre único (sin sobrescribir). El origen solo se borra después de
    publicar: ante cualquier fallo de E/S el origen queda intacto, se
    limpia el temporal/parcial y se lanza :class:`DownloadsError`.
    Conserva los permisos del archivo original.
    """
    try:
        source = Path(str(src)).expanduser()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: error público
        logger.debug("core/downloads_service.py:move_to_library origen fallo ignorado: %r", exc)
        raise DownloadsError("El archivo de origen no es válido.") from exc
    try:
        target_dir = Path(str(dest_dir)).expanduser()
    except Exception as exc:  # noqa: BLE001 - nunca lanza: error público
        logger.debug("core/downloads_service.py:move_to_library destino fallo ignorado: %r", exc)
        raise DownloadsError("La carpeta de destino no es válida.") from exc
    if not source.is_file():
        raise DownloadsError("El archivo ya no existe o no es accesible.")
    if is_incomplete_download(source.name):
        raise DownloadsError("El archivo aún se está descargando.")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DownloadsError("No se pudo crear la carpeta de destino.") from exc
    if not target_dir.is_dir():
        raise DownloadsError("El destino no es una carpeta válida.")
    try:
        if source.parent.resolve() == target_dir.resolve():
            raise DownloadsError("El archivo ya está en esa carpeta.")
    except DownloadsError:
        raise
    except OSError:
        pass
    try:
        same_fs = source.stat().st_dev == target_dir.stat().st_dev
    except OSError:
        same_fs = False

    temp_path: Path | None = None
    consumed = False
    try:
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{source.name}.",
            suffix=".part",
            dir=str(target_dir),
        )
        os.close(fd)
        # Se deja el nombre libre para que el enlace/rename al temporal
        # use el nombre único recién elegido.
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        temp_path = Path(temp_name)
        try:
            _stage_for_move(source, temp_path, same_fs=same_fs)
        except (OSError, shutil.Error) as exc:
            reason = getattr(exc, "strerror", None) or str(exc)
            raise DownloadsError(f"No se pudo mover el archivo: {reason}.") from exc

        while True:
            dest = resolve_unique_dest(target_dir, source.name)
            try:
                # Enlace duro atómico: falla con FileExistsError si otro
                # proceso creó el destino entretanto (nunca sobrescribe).
                os.link(str(temp_path), str(dest))
            except FileExistsError:
                continue
            except OSError:
                # FS sin hardlinks (FAT/red): rename tras revalidar libre.
                if dest.exists():
                    continue
                try:
                    os.replace(str(temp_path), str(dest))
                except OSError as exc:
                    reason = getattr(exc, "strerror", None) or str(exc)
                    raise DownloadsError(
                        f"No se pudo publicar el archivo movido: {reason}."
                    ) from exc
                consumed = True
            else:
                try:
                    os.unlink(str(temp_path))
                except OSError:
                    pass
                consumed = True
            break
        # Publicado con éxito: ahora sí se borra el origen. Si no se
        # puede, el archivo ya está a salvo en la biblioteca.
        try:
            os.unlink(str(source))
        except OSError as exc:
            reason = getattr(exc, "strerror", None) or str(exc)
            raise DownloadsError(
                f"El archivo se copió a la biblioteca, pero no se pudo "
                f"borrar el original: {reason}."
            ) from exc
        return dest
    finally:
        if temp_path is not None and not consumed:
            try:
                os.unlink(str(temp_path))
            except OSError:
                pass
