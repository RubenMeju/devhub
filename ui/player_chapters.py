"""Capítulos de ``PlayerWidget``: ffprobe asíncrono y marcas en las barras.

Extraído de ``ui.player_widget`` (troceo de dioses): mismos métodos y
contratos; ``PlayerWidget`` compone este mixin y la API pública no
cambia. Sin ffprobe, con error o con timeout la lista de capítulos queda
vacía: nunca lanza.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QProcess, QTimer

from ui.player_host import PlayerHostAttrs

logger = logging.getLogger("ui.player_widget")  # namespace histórico

CHAPTERS_TIMEOUT_MS = 5000


class PlayerChaptersMixin(PlayerHostAttrs):
    """Carga perezosa de capítulos vía ffprobe (QProcess) y su pintado."""

    def _init_chapters(self) -> None:
        """Crea el estado y el temporizador de timeout de capítulos."""
        self._chapters = []
        self._chapters_process = None
        self._chapters_for_path = ""
        timer = QTimer(self)  # type: ignore[arg-type]
        timer.setSingleShot(True)
        timer.setInterval(CHAPTERS_TIMEOUT_MS)
        timer.timeout.connect(self._on_chapters_timeout)
        self._chapters_timer = timer

    def chapters(self) -> list[tuple[int, str]]:
        """Capítulos actuales como ``(inicio_ms, título)``. Nunca lanza."""
        try:
            out: list[tuple[int, str]] = []
            for chapter in getattr(self, "_chapters", []) or []:
                try:
                    out.append((int(chapter.start_ms), str(chapter.title)))
                except Exception as exc:  # noqa: BLE001 - capítulo ilegible: se salta
                    logger.debug("ui/player_chapters.py:chapters capítulo ignorado: %r", exc)
                    continue
            return out
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_chapters.py:chapters fallo ignorado: %r", exc)
            return []

    def _kill_chapters_process(self) -> None:
        """Detiene y libera el ffprobe vigente (nunca lanza)."""
        try:
            timer = getattr(self, "_chapters_timer", None)
            if timer is not None:
                timer.stop()
        except RuntimeError:
            pass
        proc = getattr(self, "_chapters_process", None)
        self._chapters_process = None
        if proc is None:
            return
        try:
            proc.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        try:
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()
                proc.waitForFinished(300)
        except Exception as exc:  # noqa: BLE001 - proceso viejo ilegible
            logger.debug("ui/player_chapters.py:_kill_chapters_process kill ignorado: %r", exc)
        try:
            proc.deleteLater()
        except Exception as exc:  # noqa: BLE001 - cosmético
            logger.debug(
                "ui/player_chapters.py:_kill_chapters_process deleteLater ignorado: %r", exc
            )

    def _on_chapters_timeout(self) -> None:
        """ffprobe tardó demasiado: se descarta sin bloquear la apertura."""
        try:
            if getattr(self, "_chapters_process", None) is None:
                return
            self._chapters = []
            self._kill_chapters_process()
            self._sync_chapters_to_bars()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_chapters.py:_on_chapters_timeout fallo ignorado: %r", exc)

    def _on_chapters_process_error(self, proc=None) -> None:
        """Fallo de arranque/ejecución de ffprobe: limpieza silenciosa."""
        try:
            current = getattr(self, "_chapters_process", None)
            if proc is not None and proc is not current:
                try:
                    proc.deleteLater()
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_chapters.py:_on_chapters_process_error stale ignorado: %r", exc
                    )
                return
            self._chapters = []
            self._kill_chapters_process()
            self._sync_chapters_to_bars()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_chapters.py:_on_chapters_process_error fallo ignorado: %r", exc)

    def _start_chapters_load(self, path: object) -> None:
        """Lanza ffprobe en segundo plano para los capítulos de ``path``."""
        try:
            from core.media_chapters import ffprobe_chapters_command
        except Exception as exc:  # noqa: BLE001 - sin capítulos si core falla
            logger.debug(
                "ui/player_chapters.py:_start_chapters_load import fallo ignorado: %r", exc
            )
            return
        try:
            import shutil

            ffprobe = shutil.which("ffprobe")
            target = str(path or "")
            self._chapters = []
            self._chapters_for_path = target
            self._kill_chapters_process()
            self._sync_chapters_to_bars()
            if not ffprobe or not target:
                return
            proc = QProcess(self)  # type: ignore[arg-type]
            cmd = ffprobe_chapters_command(str(ffprobe), target)
            proc.setProgram(str(cmd[0]))
            proc.setArguments([str(a) for a in cmd[1:]])
            try:
                proc.finished.connect(
                    lambda rc=0, st=None, p=proc: self._on_chapters_finished(rc, st, p)
                )
                proc.errorOccurred.connect(
                    lambda _err=0, p=proc: self._on_chapters_process_error(p)
                )
            except Exception as exc:  # noqa: BLE001 - sin capítulos si no conecta
                logger.debug(
                    "ui/player_chapters.py:_start_chapters_load connect fallo ignorado: %r", exc
                )
                try:
                    proc.deleteLater()
                except RuntimeError:
                    pass
                return
            self._chapters_process = proc
            try:
                self._chapters_timer.start()
            except RuntimeError:
                pass
            proc.start()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_chapters.py:_start_chapters_load fallo ignorado: %r", exc)

    def _on_chapters_finished(self, returncode: int = 0, _status: object = None, proc=None) -> None:
        """Parsea la salida de ffprobe y pinta las marcas en las barras.

        Si el proceso terminado ya no es el vigente (apertura rápida de
        otro archivo), se desecha en silencio: nunca pisa los capítulos
        del archivo actual ni pierde la referencia al proceso vivo.
        """
        try:
            from core.media_chapters import parse_ffprobe_chapters

            current = getattr(self, "_chapters_process", None)
            if proc is None:
                proc = current
            if proc is not current:
                try:
                    proc.deleteLater()
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_chapters.py:_on_chapters_finished stale ignorado: %r", exc
                    )
                return
            self._chapters_process = None
            try:
                timer = getattr(self, "_chapters_timer", None)
                if timer is not None:
                    timer.stop()
            except RuntimeError:
                pass
            if proc is None:
                return
            try:
                if int(returncode) == 0:
                    raw = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
                    self._chapters = parse_ffprobe_chapters(raw)
                else:
                    self._chapters = []
            except Exception as exc:  # noqa: BLE001 - sin capítulos si no parsea
                logger.debug(
                    "ui/player_chapters.py:_on_chapters_finished parse fallo ignorado: %r", exc
                )
                self._chapters = []
            try:
                proc.deleteLater()
            except Exception as exc:  # noqa: BLE001 - cosmético
                logger.debug(
                    "ui/player_chapters.py:_on_chapters_finished deleteLater ignorado: %r", exc
                )
            self._sync_chapters_to_bars()
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin capítulos
            logger.debug("ui/player_chapters.py:_on_chapters_finished fallo ignorado: %r", exc)

    def _sync_chapters_to_bars(self) -> None:
        """Replica los capítulos a la barra embebida y a la de FS."""
        try:
            marks = self.chapters()
            for bar in (getattr(self, "_emb_bar", None), getattr(self, "_fs_overlay", None)):
                if bar is None:
                    continue
                try:
                    setter = getattr(bar, "set_chapters", None)
                    if callable(setter):
                        setter(marks)
                except Exception as exc:  # noqa: BLE001 - cosmético
                    logger.debug(
                        "ui/player_chapters.py:_sync_chapters_to_bars fallo ignorado: %r", exc
                    )
        except Exception as exc:  # noqa: BLE001 - nunca lanza: sin marcas
            logger.debug("ui/player_chapters.py:_sync_chapters_to_bars fallo ignorado: %r", exc)
