"""Auto-actualización 1-clic para Linux AppImage (MVP con SHA256).

Flujo:
  1. Descarga el asset ``.AppImage`` a ``DATA_DIR/updates/`` con progreso.
  2. Verifica SHA256 contra el ``SHA256.txt`` publicado en la Release.
  3. Sustituye el AppImage en ejecución de forma atómica y relanza.

Seguridad (MVP): solo HTTPS a GitHub, hash obligatorio antes de
``chmod +x``/ejecutar. Sin firma criptográfica todavía (ver
``docs/ACTUALIZAR.md``); si la Release no publica SHA256 se aborta.

Windows queda fuera de este MVP: el diálogo mantiene el flujo manual
(descargar .exe desde el navegador).
"""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import urllib.request
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot

USER_AGENT = "devhub-updater"
TIMEOUT_S = 30
CHUNK_BYTES = 1024 * 1024
MAX_HASH_FILE_BYTES = 1024 * 1024


def get_appimage_path() -> Path | None:
    """Ruta del AppImage en ejecución o None (dev / no-AppImage)."""
    env = os.environ.get("APPIMAGE", "").strip()
    if env:
        return Path(env)
    try:
        argv0 = sys.argv[0]
    except Exception:
        return None
    if argv0 and argv0.endswith(".AppImage"):
        return Path(argv0)
    return None


def get_updates_dir() -> Path:
    """Carpeta de descargas de actualizaciones (dentro de datos, no del bundle)."""
    from core.config import DATA_DIR

    target = DATA_DIR / "updates"
    target.mkdir(parents=True, exist_ok=True)
    return target


def can_self_update() -> tuple[bool, str]:
    """True si es posible auto-sustituir el AppImage actual."""
    current = get_appimage_path()
    if current is None:
        return False, "no-appimage"
    parent = current.parent
    try:
        if not parent.exists():
            return False, "sin-carpeta"
        if not os.access(str(parent), os.W_OK | os.X_OK):
            return False, "sin-permiso"
        if not os.access(str(current), os.W_OK):
            # El fichero en sí debe poder reemplazarse (rename lo permite
            # con permiso de carpeta, pero lo comprobamos por claridad).
            pass
    except Exception:
        return False, "sin-permiso"
    return True, ""


def parse_sha256_file(text: str, wanted_name: str) -> str | None:
    """Extrae el hash de ``wanted_name`` de un SHA256.txt (formato coreutils)."""
    wanted = wanted_name.strip()
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or len(line) < 65:
            continue
        # Formatos: "<hash>  <nombre>" o "<hash> *<nombre>"
        parts = line.split()
        if len(parts) < 2:
            continue
        digest, name = parts[0], parts[-1].lstrip("*")
        if len(digest) != 64 or any(c not in "0123456789abcdefABCDEF" for c in digest):
            continue
        if name == wanted or name.endswith("/" + wanted):
            return digest.lower()
    return None


def fetch_text(url: str, timeout: int = TIMEOUT_S) -> str:
    """GET de texto pequeño (SHA256.txt). Lanza OSError en fallo."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(MAX_HASH_FILE_BYTES + 1)
    if len(raw) > MAX_HASH_FILE_BYTES:
        raise OSError("SHA256 demasiado grande")
    return bytes(raw).decode("utf-8", errors="replace")


def download_asset(
    url: str,
    dest: Path,
    progress_cb: Callable[[int, int], None] | None = None,
    timeout: int = TIMEOUT_S,
) -> Path:
    """Descarga ``url`` a ``dest`` (sobrescribe). Lanza OSError en fallo."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        try:
            total = int(response.info().get("Content-Length") or 0)
        except Exception:
            total = 0
        done = 0
        with open(tmp, "wb") as fh:
            while True:
                chunk = response.read(CHUNK_BYTES)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if progress_cb is not None:
                    try:
                        progress_cb(done, total)
                    except Exception:
                        pass
    os.replace(tmp, dest)
    return dest


def sha256_of(path: Path) -> str:
    """SHA256 hex de un fichero (lectura por bloques)."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: Path, expected_hex: str) -> bool:
    """True si el SHA256 de ``path`` coincide (comparación insensible a caso)."""
    try:
        return sha256_of(path).lower() == expected_hex.strip().lower()
    except OSError:
        return False


def install_appimage(downloaded: Path, target: Path) -> Path:
    """Sustituye ``target`` por ``downloaded`` de forma atómica.

    - Hace ``downloaded`` ejecutable.
    - Guarda copia del anterior como ``target.bak`` (solo si existe).
    - ``os.replace`` es atómico dentro del mismo filesystem.
    """
    st = os.stat(downloaded)
    os.chmod(downloaded, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if target.exists():
        backup = target.with_name(target.name + ".bak")
        try:
            if backup.exists():
                backup.unlink()
        except OSError:
            pass
        try:
            # Conserva el anterior por si el nuevo fallara al arrancar.
            import shutil

            shutil.copy2(str(target), str(backup))
        except OSError:
            pass
    os.replace(str(downloaded), str(target))
    # Asegura ejecutable tras el rename (algunos FS lo conservan, otros no).
    try:
        st2 = os.stat(target)
        os.chmod(target, st2.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    return target


def relaunch_appimage(target: Path) -> bool:
    """Relanza ``target`` en proceso separado. Retorna False si falló."""
    try:
        from PySide6.QtCore import QProcess

        args = sys.argv[1:]
        # Evita heredar --minimized duplicados raros; se pasa tal cual.
        ok = QProcess.startDetached(str(target), args)
        return bool(ok)
    except Exception:
        return False


class DownloadWorker(QObject):
    """Descarga en QThread con progreso (no bloquea la GUI)."""

    progressed = Signal(int, int)  # done, total
    finished = Signal(str)  # ruta destino
    failed = Signal(str)  # mensaje

    def __init__(self, url: str, dest: str) -> None:
        super().__init__()
        self._url = url
        self._dest = dest

    @Slot()
    def run(self) -> None:
        try:
            download_asset(self._url, Path(self._dest), self.progressed.emit)
        except Exception as exc:  # noqa: BLE001 - se propaga como failed
            try:
                self.failed.emit(str(exc) or "descarga fallida")
            except RuntimeError:
                pass
            return
        try:
            self.finished.emit(self._dest)
        except RuntimeError:
            pass


def start_download_thread(
    parent: QObject, url: str, dest: Path, worker_holder: dict
) -> tuple[QThread, DownloadWorker]:
    """Crea QThread + DownloadWorker y lo arranca. Guarda refs en holder."""
    thread = QThread(parent)
    worker = DownloadWorker(url, str(dest))
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    worker_holder["thread"] = thread
    worker_holder["worker"] = worker
    thread.start()
    return thread, worker
