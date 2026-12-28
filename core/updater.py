"""Auto-actualización 1-clic para Linux AppImage (SHA256 + firma Ed25519).

Flujo:
  1. Descarga el asset ``.AppImage`` a ``DATA_DIR/updates/`` con progreso
     (tope de bytes y deadline total; el ``.part`` se limpia si falla).
  2. Verifica SHA256 contra el ``SHA256.txt`` publicado en la Release.
  3. Verifica la firma detached Ed25519 (``<AppImage>.sig``, base64 sobre
     el digest SHA256 binario) contra la clave pública fijada en este
     módulo. La clave privada vive solo como secret de GitHub Actions
     (``DEVHUB_UPDATE_PRIVATE_KEY_B64``); ver ``.github/workflows``.
  4. Sustituye el AppImage en ejecución de forma atómica y relanza.

Seguridad: solo HTTPS hacia hosts de GitHub, hash y firma obligatorios
antes de ``chmod +x``/ejecutar (fail-closed: sin firma, sin pubkey o con
firma inválida se aborta). Si la copia ``.bak`` de seguridad falla, la
instalación se aborta en vez de sustituir sin red de seguridad.

Windows queda fuera de este flujo: el diálogo mantiene el manual
(descargar .exe desde el navegador).
"""

from __future__ import annotations

import logging

import base64
import hashlib
import os
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot

logger = logging.getLogger(__name__)
USER_AGENT = "devhub-updater"
TIMEOUT_S = 30
CHUNK_BYTES = 1024 * 1024
MAX_HASH_FILE_BYTES = 1024 * 1024
MAX_SIGNATURE_FILE_BYTES = 64 * 1024
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
MAX_DOWNLOAD_SECONDS = 600

# Clave pública Ed25519 (32 bytes crudos, base64) del firmante de
# releases, fijada el 2026-12-18. La privada vive SOLO en el secret de
# entorno `release` de GitHub Actions
# (DEVHUB_UPDATE_PRIVATE_KEY_B64), nunca en el repo. Generación e
# instrucciones: docs/ACTUALIZAR.md. Vacía = fail-closed: ninguna
# actualización se instala hasta fijar una clave pública válida.
UPDATE_SIGNING_PUBLIC_KEY_B64 = "zm5Krm1bqgaNFJ2fnZ6Nk7ZzRdbNQM3o0lIEkUeq9/U="

_ALLOWED_EXACT_HOSTS = {"github.com"}
_ALLOWED_HOST_SUFFIXES = (".githubusercontent.com",)


def get_appimage_path() -> Path | None:
    """Ruta del AppImage en ejecución o None (dev / no-AppImage).

    ``APPIMAGE`` lo fija el runtime de AppImage, pero es una variable de
    entorno: solo se acepta si apunta a un fichero existente con sufijo
    ``.AppImage``. Así un entorno manipulado no puede designar otro
    fichero como destino de la auto-sustitución.
    """
    env = os.environ.get("APPIMAGE", "").strip()
    if env:
        candidate = Path(env)
        try:
            if candidate.is_file() and candidate.name.lower().endswith(".appimage"):
                return candidate
        except OSError:
            pass
    try:
        argv0 = sys.argv[0]
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/updater.py:get_appimage_path fallo ignorado: %r", exc)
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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/updater.py:can_self_update fallo ignorado: %r", exc)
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


def is_allowed_download_url(url: str) -> bool:
    """True si ``url`` es HTTPS hacia GitHub o su CDN de assets.

    Los ``browser_download_url`` de la API redirigen a
    ``objects.githubusercontent.com``; el host exacto ``github.com``
    cubre la descarga directa. Nada de http (downgrade) ni otros hosts.
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except (TypeError, ValueError):
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host in _ALLOWED_EXACT_HOSTS:
        return True
    return any(host.endswith(suffix) for suffix in _ALLOWED_HOST_SUFFIXES)


def validate_download_url(url: str, *, allow_file_url: bool = False) -> str:
    """Devuelve el esquema o lanza OSError si la URL no es descargable.

    ``file://`` solo con ``allow_file_url`` (tests locales); en
    producción el updater exige HTTPS+allowlist siempre.
    """
    try:
        scheme = urllib.parse.urlparse(url).scheme.lower()
    except (TypeError, ValueError) as exc:
        raise OSError(f"URL inválida: {url!r}") from exc
    if scheme == "file":
        if allow_file_url:
            return scheme
        raise OSError("Esquema file:// no permitido en el updater")
    if scheme != "https" or not is_allowed_download_url(url):
        raise OSError(f"URL no permitida para descarga: {url!r}")
    return scheme


class _AllowlistRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Revalida la allowlist de descarga en CADA salto de redirect.

    ``validate_download_url`` solo cubre la URL inicial; sin este
    handler, un 302 de github.com podría llevar la descarga (y el
    texto del hash/firma) a cualquier host HTTPS. Cada ``newurl``
    (ya resuelta a absoluta por urllib) pasa la misma validación
    antes de seguir; un salto no permitido aborta con URLError
    (subclase de OSError, como el resto de fallos de descarga).
    """

    def __init__(self, *, allow_file_url: bool = False) -> None:
        super().__init__()
        self._allow_file_url = allow_file_url

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            validate_download_url(
                newurl, allow_file_url=self._allow_file_url
            )
        except OSError as exc:
            raise urllib.error.URLError(
                f"redirect no permitido: {exc}"
            ) from exc
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_validated(request, timeout, *, allow_file_url: bool = False):
    """``urlopen`` con el handler de redirects de allowlist instalado."""
    opener = urllib.request.build_opener(
        _AllowlistRedirectHandler(allow_file_url=allow_file_url)
    )
    return opener.open(request, timeout=timeout)


def safe_release_basename(name: str) -> str | None:
    """``name`` si es un basename de asset seguro (sin rutas), si no None."""
    cleaned = (name or "").strip()
    if not cleaned or cleaned in {".", ".."}:
        return None
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        return None
    if Path(cleaned).name != cleaned:
        return None
    return cleaned


def signature_asset_name(appimage_name: str) -> str:
    """Nombre del asset de firma detached para un AppImage."""
    return f"{appimage_name}.sig"


def fetch_text(
    url: str,
    timeout: int = TIMEOUT_S,
    max_bytes: int = MAX_HASH_FILE_BYTES,
) -> str:
    """GET de texto pequeño (SHA256.txt / .sig). Lanza OSError en fallo."""
    validate_download_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 - validate_download_url antes de construir
    with _open_validated(request, timeout) as response:
        from core.http_body import read_body_bounded

        raw = read_body_bounded(response, max_bytes)
    if len(raw) > max_bytes:
        raise OSError("respuesta demasiado grande")
    return bytes(raw).decode("utf-8", errors="replace")


def download_asset(
    url: str,
    dest: Path,
    progress_cb: Callable[[int, int], None] | None = None,
    timeout: int = TIMEOUT_S,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    max_seconds: float = MAX_DOWNLOAD_SECONDS,
    *,
    allow_file_url: bool = False,
) -> Path:
    """Descarga ``url`` a ``dest`` (sobrescribe). Lanza OSError en fallo.

    Topes duros: ``max_bytes`` totales y ``max_seconds`` de reloj total
    (un servidor que gotea bytes eternamente no puede llenar el disco
    ni retener el hilo). Si algo falla, el ``.part`` se borra siempre.
    """
    validate_download_url(url, allow_file_url=allow_file_url)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Temporal mkstemp (O_EXCL, 0600, nombre impredecible) en el
    # propio directorio: el antiguo ``<dest>.part`` fijo se abría
    # siguiendo symlinks y era predecible para otro proceso local.
    tmp_fd: int | None
    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=f"{dest.name}.", suffix=".part", dir=str(dest.parent)
    )
    tmp = Path(tmp_name)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310 - validate_download_url antes de construir
    deadline = time.monotonic() + max_seconds
    try:
        # Deadline ya vencido de entrada (p. ej. max_seconds=0): abortar
        # sin descargar nada; no depender de que el primer read devuelva
        # datos para comprobar el reloj. Se usa >= porque en Windows el
        # reloj monotónico puede devolver el mismo tick en dos llamadas
        # seguidas y un > no llegaría a dispararse nunca.
        if time.monotonic() >= deadline:
            raise OSError("la descarga excedió el tiempo máximo")
        with _open_validated(
            request, timeout, allow_file_url=allow_file_url
        ) as response:
            try:
                total = int(response.info().get("Content-Length") or 0)
            except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                logger.debug("core/updater.py:<módulo> fallo ignorado: %r", exc)
                total = 0
            if total > max_bytes:
                raise OSError("la descarga supera el tamaño máximo permitido")
            done = 0
            with os.fdopen(tmp_fd, "wb") as fh:
                tmp_fd = None  # fdopen ya es dueño del descriptor
                while True:
                    chunk = response.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > max_bytes:
                        raise OSError(
                            "la descarga supera el tamaño máximo permitido"
                        )
                    if time.monotonic() >= deadline:
                        raise OSError("la descarga excedió el tiempo máximo")
                    fh.write(chunk)
                    if progress_cb is not None:
                        try:
                            progress_cb(done, total)
                        except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
                            logger.debug("core/updater.py:<módulo> fallo ignorado: %r", exc)
                fh.flush()
                os.fsync(fh.fileno())
    except BaseException:
        if tmp_fd is not None:
            try:
                os.close(tmp_fd)
            except OSError:
                pass
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.replace(tmp, dest)
    return dest


def _sha256_digest(path: Path) -> bytes:
    """Digest SHA256 binario de un fichero (lectura por bloques)."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
    return digest.digest()


def sha256_of(path: Path) -> str:
    """SHA256 hex de un fichero (lectura por bloques)."""
    return _sha256_digest(path).hex()


def verify_file(path: Path, expected_hex: str) -> bool:
    """True si el SHA256 de ``path`` coincide (comparación insensible a caso)."""
    try:
        return sha256_of(path).lower() == expected_hex.strip().lower()
    except OSError:
        return False


def parse_signature(text: str) -> bytes | None:
    """Firma Ed25519 (64 bytes) desde el ``.sig`` base64 de una línea."""
    try:
        raw = base64.b64decode((text or "").strip(), validate=True)
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/updater.py:parse_signature fallo ignorado: %r", exc)
        return None
    return raw if len(raw) == 64 else None


def verify_signature(
    path: Path,
    signature: bytes | None,
    public_key_b64: str = UPDATE_SIGNING_PUBLIC_KEY_B64,
) -> bool:
    """True si la firma Ed25519 cubre el digest SHA256 de ``path``.

    Fail-closed: sin firma, sin clave pública fijada/válida o con
    cualquier error de lectura/verificación devuelve False (nunca
    lanza): el caller debe abortar la instalación.
    """
    if not signature or not public_key_b64:
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey,
        )

        pub_raw = base64.b64decode(public_key_b64.strip(), validate=True)
        public_key = Ed25519PublicKey.from_public_bytes(pub_raw)
        public_key.verify(signature, _sha256_digest(path))
        return True
    except InvalidSignature:
        return False
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/updater.py:<módulo> fallo ignorado: %r", exc)
        return False


def install_appimage(downloaded: Path, target: Path) -> Path:
    """Sustituye ``target`` por ``downloaded`` de forma atómica.

    - Hace ``downloaded`` ejecutable.
    - Guarda copia del anterior como ``target.bak`` (solo si existe).
      Si esa copia falla se ABORTA (OSError): nunca se sustituye el
      binario en ejecución sin la red de seguridad prometida al usuario.
    - ``os.replace`` es atómico dentro del mismo filesystem.
    """
    st = os.stat(downloaded)
    os.chmod(downloaded, st.st_mode | stat.S_IXUSR)
    if target.exists():
        backup = target.with_name(target.name + ".bak")
        try:
            if backup.exists():
                backup.unlink()
        except OSError:
            pass
        # Conserva el anterior por si el nuevo fallara al arrancar.
        # Sin .bak verificado no se instala (propaga OSError).
        import shutil

        shutil.copy2(str(target), str(backup))
    os.replace(str(downloaded), str(target))
    # Asegura ejecutable tras el rename (algunos FS lo conservan, otros no).
    try:
        st2 = os.stat(target)
        os.chmod(target, st2.st_mode | stat.S_IXUSR)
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
    except Exception as exc:  # noqa: BLE001 - nunca lanza: fallback documentado + log
        logger.debug("core/updater.py:relaunch_appimage fallo ignorado: %r", exc)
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


class VerifyInstallWorker(QObject):
    """Verifica SHA256 + firma e instala el AppImage fuera del hilo GUI.

    Antes esto corría en el handler del diálogo: ``fetch_text`` (30 s),
    el hash del AppImage completo y la copia de la instalación
    congelaban la ventana. Emite el mensaje listo para mostrar; en
    fallo de hash/firma la descarga se borra (descartada).
    """

    verified = Signal(str)  # ruta destino ya instalada
    failed = Signal(str)  # mensaje para el usuario

    def __init__(
        self,
        dest: Path,
        asset_name: str,
        hash_url: str,
        signature_url: str,
    ) -> None:
        super().__init__()
        self._dest = dest
        self._asset_name = asset_name
        self._hash_url = hash_url
        self._signature_url = signature_url

    def _discard(self) -> None:
        try:
            self._dest.unlink(missing_ok=True)
        except OSError:
            pass

    @Slot()
    def run(self) -> None:
        try:
            try:
                text = fetch_text(self._hash_url)
                expected = parse_sha256_file(text, self._asset_name)
            except Exception as exc:  # noqa: BLE001 - mensaje al usuario
                self.failed.emit(f"No se pudo verificar el SHA256: {exc}")
                return
            if not expected:
                self.failed.emit(
                    "No se encontró el hash de este asset en el SHA256 "
                    "publicado: no se instala por seguridad."
                )
                return
            if not verify_file(self._dest, expected):
                self._discard()
                self.failed.emit("El SHA256 no coincide: descarga descartada.")
                return
            # Firma Ed25519 obligatoria (fail-closed): un SHA256
            # coincidente no basta si la Release está comprometida.
            try:
                if not self._signature_url:
                    raise OSError("la release no publica el asset de firma")
                sig_text = fetch_text(
                    self._signature_url,
                    max_bytes=MAX_SIGNATURE_FILE_BYTES,
                )
                signature = parse_signature(sig_text)
            except Exception as exc:  # noqa: BLE001 - mensaje al usuario
                self.failed.emit(f"No se pudo obtener la firma: {exc}")
                return
            if not verify_signature(self._dest, signature):
                self._discard()
                self.failed.emit(
                    "La firma Ed25519 no es válida: descarga descartada "
                    "por seguridad."
                )
                return
            target = get_appimage_path()
            if target is None:
                self.failed.emit("No se localizó el AppImage en ejecución.")
                return
            try:
                install_appimage(self._dest, target)
            except Exception as exc:  # noqa: BLE001 - mensaje al usuario
                self.failed.emit(f"No se pudo instalar: {exc}")
                return
        except Exception as exc:  # noqa: BLE001 - red de seguridad final
            try:
                self.failed.emit(str(exc) or "verificación fallida")
            except RuntimeError:
                pass
            return
        try:
            self.verified.emit(str(self._dest))
        except RuntimeError:
            pass


def start_verify_thread(
    parent: QObject, worker: VerifyInstallWorker, worker_holder: dict
) -> QThread:
    """Mueve ``worker`` a un QThread nuevo y lo arranca (patrón download)."""
    thread = QThread(parent)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.verified.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    worker_holder["verify_thread"] = thread
    worker_holder["verify_worker"] = worker
    thread.start()
    return thread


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
