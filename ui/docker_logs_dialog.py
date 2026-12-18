"""Diálogo de logs de un contenedor Docker (Fase D).

Solo lectura: ``QPlainTextEdit`` no editable, fuente monoespaciada del
sistema, tema negro. Botones Actualizar y Copiar. La obtención corre en
``DockerActionWorker`` (el diálogo nunca bloquea).
"""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ui.theme import BORDER, SURFACE, TEXT, TEXT_MUTED

# Workers desvinculados al cerrar con la descarga aún en curso: la
# referencia fuerte evita que Qt destruya un QThread en marcha cuando
# el diálogo se borra vía WA_DeleteOnClose; se liberan en `finished`.
_DETACHED_WORKERS: set = set()


class DockerLogsDialog(QDialog):
    """Muestra logs puntuales (``--tail N``, sin ``-f``)."""

    def __init__(
        self,
        name: str,
        parent: QWidget | None = None,
        tail: int = 200,
    ) -> None:
        super().__init__(parent)
        self._name = str(name)
        self._tail = tail
        self._known: set[str] | None = None
        self._worker = None
        self.setWindowTitle(f"Logs · {self._name}")
        self.setMinimumSize(640, 420)
        self.resize(720, 480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        self.info_label = QLabel(f"Contenedor «{self._name}» · últimas {tail} líneas")
        self.info_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addWidget(self.info_label)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        try:
            mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
            self.text.setFont(mono)
        except Exception:
            pass
        self.text.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {SURFACE}; "
            f"color: {TEXT}; border: 1px solid {BORDER}; border-radius: 8px; }}"
        )
        self.text.setPlainText("Cargando logs…")
        layout.addWidget(self.text, 1)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.setToolTip("Vuelve a pedir los logs")
        self.btn_refresh.clicked.connect(self.refresh_logs)
        row.addWidget(self.btn_refresh)
        self.btn_copy = QPushButton("Copiar")
        self.btn_copy.setToolTip("Copia los logs al portapapeles")
        self.btn_copy.clicked.connect(self._copy_to_clipboard)
        row.addWidget(self.btn_copy)
        self.btn_close = QPushButton("Cerrar")
        self.btn_close.clicked.connect(self.reject)
        row.addWidget(self.btn_close)
        layout.addWidget(row)

    def set_known(self, known: Any) -> None:
        """Fija la lista conocida para validar el nombre."""
        try:
            self._known = set(known) if known is not None else None
        except Exception:
            self._known = None

    def refresh_logs(self) -> None:
        """Pide los logs en 2º plano. Nunca bloquea ni lanza."""
        if self._worker is not None:
            try:
                if self._worker.isRunning():
                    return
            except RuntimeError:
                pass
        try:
            self.btn_refresh.setEnabled(False)
            self.status_label.setText("Consultando…")
        except RuntimeError:
            pass
        try:
            from core.docker_actions import DockerActionWorker

            worker = DockerActionWorker(
                "logs", self._name, known=self._known,
                parent=self, tail=self._tail,
            )
            worker.action_finished.connect(self._on_logs_finished)
            worker.finished.connect(worker.deleteLater)
            self._worker = worker
            worker.start()
        except Exception:
            try:
                self.btn_refresh.setEnabled(True)
                self.status_label.setText("No se pudieron pedir los logs.")
            except RuntimeError:
                pass

    def _on_logs_finished(self, payload: dict) -> None:
        try:
            data = dict(payload or {})
        except Exception:
            data = {}
        try:
            self.btn_refresh.setEnabled(True)
        except RuntimeError:
            pass
        if bool(data.get("ok")):
            try:
                self.text.setPlainText(str(data.get("output") or "(sin salida)"))
                self.status_label.setText(str(data.get("message") or ""))
            except RuntimeError:
                pass
        else:
            try:
                self.status_label.setText(str(data.get("message") or "Error."))
            except RuntimeError:
                pass

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        worker = self._worker
        if worker is not None:
            try:
                if worker.isRunning():
                    _DETACHED_WORKERS.add(worker)
                    try:
                        worker.action_finished.disconnect()
                    except (RuntimeError, TypeError):
                        pass

                    def _release(
                        _ref=worker,
                    ) -> None:
                        _DETACHED_WORKERS.discard(_ref)
                        try:
                            _ref.deleteLater()
                        except RuntimeError:
                            pass

                    try:
                        worker.finished.connect(_release)
                    except (RuntimeError, TypeError):
                        pass
                    worker.setParent(None)
            except RuntimeError:
                pass
        super().closeEvent(event)

    def _copy_to_clipboard(self) -> None:
        try:
            clipboard = QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(self.text.toPlainText())
                self.status_label.setText("Copiado al portapapeles.")
        except Exception:
            pass
