"""Diálogo de actualización (exclusivamente informativo y manual).

Muestra versión instalada/nueva, fecha, novedades y botones para abrir
la URL oficial de GitHub Releases. Nunca descarga ni instala nada.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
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
    """Aviso de nueva versión o resultado de comprobación manual."""

    def __init__(self, info: UpdateInfo, parent: Any = None) -> None:
        super().__init__(parent)
        self._info = info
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

        if info.hash_asset_url:
            hint = QLabel(
                "La release publica un SHA256. Tras descargar, verifícalo con "
                f"<a href=\"{info.hash_asset_url}\">{info.hash_asset_name or 'SHA256'}</a> "
                "y <i>sha256sum</i> (Linux) o <i>Get-FileHash</i> (Windows) "
                "antes de usar el binario."
            )
            hint.setWordWrap(True)
            hint.setOpenExternalLinks(True)
            layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._download_btn: QPushButton | None = None
        self._news_btn: QPushButton | None = None
        self._skip_btn: QPushButton | None = None
        if info.available:
            self._download_btn = buttons.addButton(
                "Descargar actualización", QDialogButtonBox.ButtonRole.ActionRole
            )
            self._news_btn = buttons.addButton(
                "Ver novedades", QDialogButtonBox.ButtonRole.ActionRole
            )
            self._skip_btn = buttons.addButton(
                "Omitir esta versión", QDialogButtonBox.ButtonRole.ActionRole
            )
            assert self._download_btn is not None
            assert self._news_btn is not None
            assert self._skip_btn is not None
            self._download_btn.clicked.connect(self._open_download)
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

    # -- acciones ------------------------------------------------------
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
