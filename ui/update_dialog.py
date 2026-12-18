"""Diálogo de actualización: aviso + auto-update 1-clic (Linux AppImage).

- Linux AppImage: botón "Actualizar ahora" descarga con progreso,
  verifica SHA256, sustituye el AppImage y ofrece reiniciar.
- Windows / sin AppImage escribible: mantiene el flujo manual
  (abrir la Release en el navegador).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from core.update_check import UpdateInfo
from core.update_worker import UpdateController


def _format_date(published_at: str | None) -> str:
    if not published_at:
        return "—"
    return published_at[:10]


def _format_size(size: int | None) -> str:
    if not isinstance(size, int) or size <= 0:
        return "—"
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(1, size // 1024)} KB"


class UpdateDialog(QDialog):
    """Aviso de nueva versión con auto-update opcional."""

    def __init__(self, info: UpdateInfo, parent: Any = None) -> None:
        super().__init__(parent)
        self._info = info
        self._worker_holder: dict = {}
        self.setWindowTitle("Actualización de DevHub")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)

        if info.available and info.latest:
            layout.addWidget(QLabel("Hay una versión nueva disponible."))
        elif info.error:
            layout.addWidget(QLabel("No se pudo comprobar si hay novedades."))
        elif info.prerelease_only:
            layout.addWidget(
                QLabel("Solo hay versiones preliminares; sin novedad estable.")
            )
        else:
            layout.addWidget(QLabel("Ya tienes la última versión estable."))

        grid = [
            ("Versión instalada:", info.current),
            ("Nueva versión:", info.latest or "—"),
            ("Publicada:", _format_date(info.published_at)),
        ]
        if info.asset_name:
            grid.append(
                (
                    "Descarga:",
                    f"{info.asset_name} ({_format_size(info.asset_size)})",
                )
            )
        for label, value in grid:
            row = QHBoxLayout()
            key = QLabel(label)
            key.setMinimumWidth(130)
            row.addWidget(key)
            val = QLabel(value)
            val.setWordWrap(True)
            row.addWidget(val, 1)
            layout.addLayout(row)

        if info.notes:
            layout.addWidget(QLabel("Novedades:"))
            browser = QTextBrowser()
            browser.setPlainText(info.notes)
            browser.setMaximumHeight(220)
            layout.addWidget(browser)

        if info.error:
            detail = QLabel(f"Detalle: {info.error}")
            detail.setWordWrap(True)
            layout.addWidget(detail)

        # Estado del auto-update (progreso / mensajes).
        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setVisible(False)
        layout.addWidget(self._status)
        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        self._progress.setVisible(False)
        layout.addWidget(self._progress)

        if info.hash_asset_url:
            hint = QLabel(
                "La release publica SHA256 y firma Ed25519: el actualizador "
                "los verifica automáticamente antes de instalar."
            )
            hint.setWordWrap(True)
            layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._download_btn: QPushButton | None = None
        self._update_btn: QPushButton | None = None
        self._news_btn: QPushButton | None = None
        self._skip_btn: QPushButton | None = None
        if info.available:
            if self._can_auto_update(info):
                self._update_btn = buttons.addButton(
                    "Actualizar ahora", QDialogButtonBox.ButtonRole.ActionRole
                )
                assert self._update_btn is not None
                self._update_btn.clicked.connect(self._start_auto_update)
            else:
                self._download_btn = buttons.addButton(
                    "Descargar actualización", QDialogButtonBox.ButtonRole.ActionRole
                )
                assert self._download_btn is not None
                self._download_btn.clicked.connect(self._open_download)
            self._news_btn = buttons.addButton(
                "Ver novedades", QDialogButtonBox.ButtonRole.ActionRole
            )
            self._skip_btn = buttons.addButton(
                "Omitir esta versión", QDialogButtonBox.ButtonRole.ActionRole
            )
            assert self._news_btn is not None
            assert self._skip_btn is not None
            self._news_btn.clicked.connect(self._open_news)
            self._skip_btn.clicked.connect(self._skip_version)
        elif info.url and (info.error or info.prerelease_only):
            self._news_btn = buttons.addButton(
                "Ver releases", QDialogButtonBox.ButtonRole.ActionRole
            )
            assert self._news_btn is not None
            self._news_btn.clicked.connect(self._open_news)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # -- capacidades ---------------------------------------------------
    @staticmethod
    def _can_auto_update(info: UpdateInfo) -> bool:
        """Solo Linux + asset AppImage + AppImage actual escribible."""
        try:
            from core import updater as _up
            from core.platform_utils import is_windows as _is_win
        except Exception:
            return False
        if _is_win():
            return False
        if not info.asset_url or not info.asset_name:
            return False
        if not info.signature_asset_url:
            # Sin firma Ed25519 no hay auto-update (fail-closed):
            # el diálogo ofrecerá la descarga manual en el navegador.
            return False
        if "appimage" not in info.asset_name.lower():
            return False
        ok, _reason = _up.can_self_update()
        return ok

    # -- acciones manuales ----------------------------------------------
    def _open_download(self) -> None:
        target = self._info.asset_url or self._info.url
        if target:
            QDesktopServices.openUrl(QUrl(target))

    def _open_news(self) -> None:
        if self._info.url:
            QDesktopServices.openUrl(QUrl(self._info.url))

    def _skip_version(self) -> None:
        if self._info.latest:
            UpdateController.mark_skipped(self._info.latest)
        self.reject()

    # -- auto-update ----------------------------------------------------
    def _set_status(self, text: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))

    def _start_auto_update(self) -> None:
        from core import updater as _up

        info = self._info
        if not info.asset_url or not info.asset_name:
            self._set_status("Esta release no trae asset para tu plataforma.")
            return
        if not info.hash_asset_url:
            self._set_status(
                "La release no publica SHA256: por seguridad no se instala "
                "automáticamente. Descárgala manualmente desde GitHub."
            )
            return
        if not info.signature_asset_url:
            self._set_status(
                "La release no publica firma (.sig): por seguridad no se "
                "instala automáticamente. Descárgala manualmente desde GitHub."
            )
            return
        safe_name = _up.safe_release_basename(info.asset_name)
        if safe_name is None:
            self._set_status(
                "Nombre de asset no válido en la release: se aborta por seguridad."
            )
            return
        if self._update_btn is not None:
            self._update_btn.setEnabled(False)
        self._progress.setVisible(True)
        self._progress.setValue(0)
        self._set_status("Descargando actualización…")

        try:
            dest = _up.get_updates_dir() / safe_name
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"No se pudo preparar la descarga: {exc}")
            return
        _up.start_download_thread(self, info.asset_url, dest, self._worker_holder)
        worker = self._worker_holder.get("worker")
        try:
            worker.progressed.connect(self._on_progress)  # type: ignore[union-attr]
            worker.finished.connect(self._on_downloaded)  # type: ignore[union-attr]
            worker.failed.connect(self._on_failed)  # type: ignore[union-attr]
        except RuntimeError:
            pass

    def _on_progress(self, done: int, total: int) -> None:
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self._progress.setValue(pct)
            self._set_status(f"Descargando… {pct}% ({_format_size(done)})")
        else:
            self._set_status(f"Descargando… {_format_size(done)}")

    def _on_failed(self, message: str) -> None:
        self._set_status(f"Descarga fallida: {message}")
        if self._update_btn is not None:
            self._update_btn.setEnabled(True)

    def _on_downloaded(self, dest_str: str) -> None:
        from core import updater as _up

        info = self._info
        dest = Path(dest_str)
        self._progress.setValue(100)
        self._set_status("Verificando integridad (SHA256)…")
        QApplication.processEvents()
        try:
            expected = None
            if info.hash_asset_url and info.asset_name:
                text = _up.fetch_text(info.hash_asset_url)
                expected = _up.parse_sha256_file(text, info.asset_name)
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"No se pudo verificar el SHA256: {exc}")
            if self._update_btn is not None:
                self._update_btn.setEnabled(True)
            return
        if not expected:
            self._set_status(
                "No se encontró el hash de este asset en el SHA256 publicado: "
                "no se instala por seguridad."
            )
            if self._update_btn is not None:
                self._update_btn.setEnabled(True)
            return
        if not _up.verify_file(dest, expected):
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            self._set_status("El SHA256 no coincide: descarga descartada.")
            if self._update_btn is not None:
                self._update_btn.setEnabled(True)
            return
        # Firma Ed25519 obligatoria (fail-closed): un SHA256 coincidente
        # no basta si la Release está comprometida; la firma ata el
        # digest a la clave privada del firmante.
        self._set_status("Verificando firma (Ed25519)…")
        QApplication.processEvents()
        try:
            if not info.signature_asset_url:
                raise OSError("la release no publica el asset de firma")
            sig_text = _up.fetch_text(
                info.signature_asset_url,
                max_bytes=_up.MAX_SIGNATURE_FILE_BYTES,
            )
            signature = _up.parse_signature(sig_text)
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"No se pudo obtener la firma: {exc}")
            if self._update_btn is not None:
                self._update_btn.setEnabled(True)
            return
        if not _up.verify_signature(dest, signature):
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            self._set_status(
                "La firma Ed25519 no es válida: descarga descartada por seguridad."
            )
            if self._update_btn is not None:
                self._update_btn.setEnabled(True)
            return
        target = _up.get_appimage_path()
        if target is None:
            self._set_status("No se localizó el AppImage en ejecución.")
            return
        try:
            _up.install_appimage(dest, target)
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"No se pudo instalar: {exc}")
            if self._update_btn is not None:
                self._update_btn.setEnabled(True)
            return
        self._set_status("Actualización instalada. Reinicia para usarla.")
        answer = QMessageBox.question(
            self,
            "DevHub actualizado",
            f"Se instaló {info.latest}. ¿Reiniciar ahora?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer == QMessageBox.StandardButton.Yes:
            if _up.relaunch_appimage(target):
                QApplication.quit()
            else:
                QMessageBox.warning(
                    self,
                    "DevHub",
                    "No se pudo relanzar solo. Cierra y abre de nuevo el AppImage.",
                )
        self.accept()
