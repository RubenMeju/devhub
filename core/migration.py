"""Migración segura y no destructiva de datos legacy a rutas por SO.

Reglas aprobadas (nunca se violan):

1. Copiar, nunca mover. El origen jamás se modifica ni elimina.
2. Nunca sobrescribir archivos personales diferentes en destino.
3. Si ``vault.enc`` existe en origen y destino con contenido diferente,
   detener la migración (``needs_user_intervention=True``) y no copiarlo.
   No se crean copias extra de la bóveda (evita duplicar secretos).
4. Para otros archivos diferentes se conservan ambos: el destino se queda
   intacto y el legacy se copia como ``<nombre>.migrated-from-legacy``.
5. Backup previo del estado de destino + verificación SHA256 post-copia.
6. Informe ``migration_report[-<stamp>].json`` en el directorio de datos nuevo.
7. Copias atómicas (temporal + fsync + ``os.replace``, Fase 4): una
   interrupción a mitad de copia nunca deja un destino truncado que
   la siguiente pasada confunda con un conflicto.

Solo se prueba con directorios temporales y datos ficticios hasta que el
usuario autorice la activación real (ver tests/test_migration.py).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import hashlib
import json
import os
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.atomic_write import (
    atomic_copy_file,
    atomic_copy_file_no_overwrite,
    atomic_write_bytes,
)
from core.filelock import file_lock

# Serializa la migración entre hilos (este proceso) y entre procesos
# (file_lock sobre new_data/.migration.lock). Sin esto, dos pasadas
# concurrentes pueden decidir con exists() y pisarse al copiar.
_MIGRATION_THREAD_LOCK = threading.Lock()
MIGRATION_MARKER_NAME = "migration_completed.json"

VAULT_NAME = "vault.enc"
CONFIG_NAME = "config.json"
# Ficheros de datos conocidos (en el dir de datos, salvo config.json).
DATA_FILES = ("vault.enc", "tasks.json", "media_history.json", "media_tmdb_cache.json")
POSTERS_DIRNAME = "media_posters"


def file_sha256(path: Path) -> str:
    """SHA256 hex de un fichero."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _ensure_private_dir(directory: Path) -> None:
    """Crea ``directory`` (y padres) con ``0700`` si falta."""
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        try:
            directory.chmod(0o700)
        except OSError:
            pass


def _copy_verified(src: Path, dst: Path, *, no_overwrite: bool = False) -> str:
    """Copia src->dst de forma atómica y verifica SHA256.

    Retorna el hash. Lanza OSError/IOError. Atómica vía
    ``core.atomic_write`` (Fase 4): si la copia se interrumpe, el
    temporal se limpia y ``dst`` ni aparece (o conserva su contenido
    previo), nunca un fichero truncado a medias. Con ``no_overwrite``
    la publicación usa ``os.link``: si el destino aparece durante la
    copia se lanza ``FileExistsError`` en vez de sobrescribir.
    """
    _ensure_private_dir(dst.parent)
    if no_overwrite:
        atomic_copy_file_no_overwrite(src, dst)
    else:
        atomic_copy_file(src, dst)
    if dst.name == VAULT_NAME:
        # La copia migrada de la bóveda nace con ACL solo-usuario en
        # Windows (atomic_write ignora el modo ahí); best-effort.
        try:
            from core.platform_utils import secure_vault_file

            secure_vault_file(dst)
        except Exception as exc:  # noqa: BLE001 - ACL best-effort (ver comentario superior)
            logger.debug("core/migration.py: fallo ignorado %r", exc)
    src_hash = file_sha256(src)
    dst_hash = file_sha256(dst)
    if src_hash != dst_hash:
        raise IOError(f"Verificación SHA256 falló para {dst.name}")
    return dst_hash


def _migrate_one_file(
    src: Path,
    dst: Path,
    backup_dir: Path,
    entry_log: list[dict[str, Any]],
    state: dict[str, Any],
) -> None:
    """Migra un fichero según las reglas. Nunca sobrescribe destino."""
    name = src.name
    # Un symlink en el árbol legacy copiaría contenido de fuera del
    # árbol (o escribiría fuera vía un padre enlazado): se salta.
    try:
        if src.is_symlink():
            entry_log.append({"file": name, "status": "skipped_symlink"})
            state["identical"] += 1
            return
    except OSError:
        pass
    if not src.is_file():
        entry_log.append({"file": name, "status": "source_missing"})
        return

    src_hash = file_sha256(src)

    if not dst.exists():
        # Backup no necesario (dst no existe), copiar + verificar.
        # no_overwrite: si otro proceso crea dst en la ventana, la
        # copia falla cerrada (copy_error) en vez de pisarlo.
        try:
            dst_hash = _copy_verified(src, dst, no_overwrite=True)
        except OSError as exc:
            entry_log.append({
                "file": name, "status": "copy_error", "error": str(exc),
                "src_sha256": src_hash,
            })
            state["errors"] += 1
            return
        entry_log.append({
            "file": name, "status": "copied",
            "src_sha256": src_hash, "dst_sha256": dst_hash,
        })
        state["copied"] += 1
        return

    if dst.is_file():
        dst_hash = file_sha256(dst)
        if src_hash == dst_hash:
            entry_log.append({
                "file": name, "status": "skipped_identical", "sha256": src_hash,
            })
            state["identical"] += 1
            return
        # Difieren: conservar ambos, jamás sobrescribir.
        if name == VAULT_NAME:
            # Parada de seguridad: dos bóvedas distintas.
            entry_log.append({
                "file": name, "status": "vault_conflict_stop",
                "src_sha256": src_hash, "dst_sha256": dst_hash,
                "src": str(src), "dst": str(dst),
            })
            state["needs_user_intervention"] = True
            state["vault_conflict"] = True
            return
        # Backup del destino existente (solo lectura, no se toca el original).
        try:
            _ensure_private_dir(backup_dir)
            atomic_copy_file(dst, backup_dir / f"{name}.pre-migration")
        except OSError:
            pass
        alt = dst.with_name(dst.name + ".migrated-from-legacy")
        counter = 1
        while alt.exists():
            try:
                if alt.is_file() and file_sha256(alt) == src_hash:
                    entry_log.append({
                        "file": name, "status": "skipped_identical_alt",
                        "alt": str(alt),
                    })
                    state["identical"] += 1
                    return
            except OSError:
                pass
            counter += 1
            alt = dst.with_name(f"{dst.name}.migrated-from-legacy.{counter}")
        try:
            alt_hash = _copy_verified(src, alt, no_overwrite=True)
        except OSError as exc:
            entry_log.append({
                "file": name, "status": "copy_error", "error": str(exc),
                "src_sha256": src_hash,
            })
            state["errors"] += 1
            return
        entry_log.append({
            "file": name, "status": "preserved_both",
            "dst_sha256": dst_hash, "alt": str(alt), "alt_sha256": alt_hash,
        })
        state["preserved_both"] += 1
        return

    entry_log.append({"file": name, "status": "dst_not_regular_file"})
    state["errors"] += 1


def migrate_legacy_to_new(
    legacy_data_dir: Path | str,
    legacy_config_dir: Path | str,
    new_data_dir: Path | str,
    new_config_dir: Path | str,
) -> dict[str, Any]:
    """Migración serializada (hilo + proceso) sobre la implementación.

    El lock de fichero vive en ``new_data/.migration.lock``; tomarlo
    dos veces en el mismo proceso desde dos hilos lo serializa antes
    el lock de hilo, y dos procesos se excluyen vía ``flock``/msvcrt.
    """
    new_data = Path(new_data_dir)
    new_config = Path(new_config_dir)
    with _MIGRATION_THREAD_LOCK:
        _ensure_private_dir(new_data)
        _ensure_private_dir(new_config)
        with file_lock(new_data / ".migration.lock"):
            return _migrate_legacy_to_new_unlocked(
                legacy_data_dir, legacy_config_dir, new_data, new_config
            )


def _migrate_legacy_to_new_unlocked(
    legacy_data_dir: Path | str,
    legacy_config_dir: Path | str,
    new_data_dir: Path | str,
    new_config_dir: Path | str,
) -> dict[str, Any]:
    """Ejecuta la migración copy-only. Retorna el informe (dict).

    Efectos en disco: crea dirs nuevos, backup, copias verificadas e
    informe. Jamás modifica ni elimina el origen ni sobrescribe destino.
    """
    legacy_data = Path(legacy_data_dir)
    legacy_config = Path(legacy_config_dir)
    new_data = Path(new_data_dir)
    new_config = Path(new_config_dir)

    report: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "legacy_data_dir": str(legacy_data),
        "legacy_config_dir": str(legacy_config),
        "new_data_dir": str(new_data),
        "new_config_dir": str(new_config),
        "migrated": False,
        "copied": 0,
        "identical": 0,
        "preserved_both": 0,
        "errors": 0,
        "needs_user_intervention": False,
        "vault_conflict": False,
        "files": [],
    }

    try:
        if legacy_data.resolve() == new_data.resolve() and (
            legacy_config.resolve() == new_config.resolve()
        ):
            report["reason"] = "same_dirs_noop"
            return report
    except OSError:
        pass

    if not legacy_data.is_dir() and not legacy_config.is_dir():
        report["reason"] = "no_legacy_data"
        return report

    stamp = _stamp()
    _ensure_private_dir(new_data)
    _ensure_private_dir(new_config)
    backup_dir = new_data / "migration_backup" / stamp
    _ensure_private_dir(backup_dir)

    state = {
        "copied": 0, "identical": 0, "preserved_both": 0, "errors": 0,
        "needs_user_intervention": False, "vault_conflict": False,
    }
    entries: list[dict[str, Any]] = []

    # 1. config.json (dir de config).
    _migrate_one_file(
        legacy_config / CONFIG_NAME, new_config / CONFIG_NAME,
        backup_dir, entries, state,
    )
    if state.get("vault_conflict"):
        pass  # config nunca es vault; continuar con datos salvo vault.

    # 2. Ficheros de datos conocidos.
    for name in DATA_FILES:
        _migrate_one_file(
            legacy_data / name, new_data / name, backup_dir, entries, state
        )
        if state.get("vault_conflict"):
            # Detener: no seguir copiando tras conflicto de bóveda.
            entries.append({"file": "__migration__", "status": "stopped_on_vault_conflict"})
            break

    # 3. Posters (árbol): solo si no hubo parada por vault.
    if not state.get("vault_conflict"):
        src_posters = legacy_data / POSTERS_DIRNAME
        dst_posters = new_data / POSTERS_DIRNAME
        if src_posters.is_dir():
            # Con symlinks dentro, copytree los seguiría fuera del
            # árbol: en ese caso se usa la fusión fichero a fichero,
            # que salta los enlaces uno a uno.
            _tree_has_symlink = any(
                p.is_symlink() for p in src_posters.rglob("*")
            )
            if not dst_posters.exists() and not _tree_has_symlink:
                # Árbol vía temporal + os.replace: una interrupción ya
                # no deja un árbol de pósters parcial visible en el
                # destino (huérfano temporal limpiado en el except).
                tmp_posters = new_data / (
                    f".{POSTERS_DIRNAME}.tmp-{stamp}-{uuid.uuid4().hex[:8]}"
                )
                try:
                    shutil.copytree(src_posters, tmp_posters)
                    os.replace(tmp_posters, dst_posters)
                    entries.append({"file": POSTERS_DIRNAME, "status": "copied_tree"})
                    state["copied"] += 1
                except OSError as exc:
                    shutil.rmtree(tmp_posters, ignore_errors=True)
                    entries.append({
                        "file": POSTERS_DIRNAME, "status": "copy_error",
                        "error": str(exc),
                    })
                    state["errors"] += 1
            else:
                # Fusión file a file sin sobrescribir.
                count = 0
                for src_file in sorted(src_posters.rglob("*")):
                    if not src_file.is_file():
                        continue
                    rel = src_file.relative_to(src_posters)
                    _migrate_one_file(
                        src_file, dst_posters / rel, backup_dir, entries, state
                    )
                    count += 1
                    if state.get("vault_conflict"):  # imposible en posters, defensa
                        break
                entries.append({
                    "file": POSTERS_DIRNAME, "status": "merged_tree",
                    "examined": count,
                })
        else:
            entries.append({"file": POSTERS_DIRNAME, "status": "source_missing"})

    report.update({
        "migrated": True,
        "copied": state["copied"],
        "identical": state["identical"],
        "preserved_both": state["preserved_both"],
        "errors": state["errors"],
        "needs_user_intervention": state["needs_user_intervention"],
        "vault_conflict": state["vault_conflict"],
        "files": entries,
    })

    # 4. Informe en disco: nunca sobrescribir uno previo.
    report_name = Path("migration_report.json")
    report_path = new_data / report_name
    if report_path.exists():
        report_path = new_data / f"migration_report-{stamp}.json"
    try:
        atomic_write_bytes(
            report_path,
            (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode(
                "utf-8"
            ),
        )
        report["report_path"] = str(report_path)
    except OSError as exc:
        report["report_write_error"] = str(exc)

    return report


def run_legacy_migration_if_needed(
    legacy_data_dir: Path | str | None = None,
    legacy_config_dir: Path | str | None = None,
    new_data_dir: Path | str | None = None,
    new_config_dir: Path | str | None = None,
) -> dict[str, Any] | None:
    """Migración real con rutas por defecto (solo si difieren).

    En Linux legacy == nuevo → no-op. En Windows con restos de rutas
    antiguas → migra. Retorna informe o None si no procedía.
    Los tests deben pasar dirs temporales explícitos.
    """
    from core import platform_utils

    legacy_data = Path(legacy_data_dir) if legacy_data_dir else platform_utils.legacy_linux_data_dir()
    legacy_config = Path(legacy_config_dir) if legacy_config_dir else platform_utils.legacy_linux_config_dir()
    new_data = Path(new_data_dir) if new_data_dir else platform_utils.data_dir()
    new_config = Path(new_config_dir) if new_config_dir else platform_utils.config_dir()

    try:
        same = (
            legacy_data.resolve() == new_data.resolve()
            and legacy_config.resolve() == new_config.resolve()
        )
    except OSError:
        same = False
    if same:
        return None
    if not legacy_data.is_dir() and not legacy_config.is_dir():
        return None
    # Marcador de completada: ensure_directories() se llama en cada
    # guardado de config; sin marcador, la migración (hashes + informe)
    # se repetía entera para siempre. Solo se marca si la pasada acabó
    # sin errores ni intervención pendiente; si no, se reintenta.
    marker = new_data / MIGRATION_MARKER_NAME
    try:
        if marker.is_file():
            done = json.loads(marker.read_text(encoding="utf-8"))
            if (
                done.get("legacy_data_dir") == str(legacy_data)
                and done.get("legacy_config_dir") == str(legacy_config)
            ):
                return None
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    report = migrate_legacy_to_new(legacy_data, legacy_config, new_data, new_config)
    if not report.get("errors") and not report.get("needs_user_intervention"):
        try:
            _ensure_private_dir(new_data)
            atomic_write_bytes(
                marker,
                (
                    json.dumps(
                        {
                            "legacy_data_dir": str(legacy_data),
                            "legacy_config_dir": str(legacy_config),
                            "migrated": True,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                ).encode("utf-8"),
            )
        except (OSError, TypeError, ValueError):
            pass
    return report
