"""Mínimos de cobertura por fichero (Fase 1, auditoría 2026-12).

El ratchet global (``fail_under`` en pyproject) dejaba módulos enteros
al 0 % tras un total aceptable (latency_probe, diálogos de logs/música/
series/atajos/actualización). Este script lee el ``coverage.xml`` del
job de CI y falla si:

- cualquier fichero de ``core/``/``ui/`` queda < 1 % (combinado
  líneas+ramas), salvo exenciones documentadas, o
- un fichero con mínimo explícito baja de su umbral.

Uso: ``python scripts/check_file_coverage.py [coverage.xml]``
(devuelve 1 si hay incumplimientos). Los umbrales son conservadores
frente a lo medido con la suite rápida (margen para la varianza
entre runners/versiones de Python): al mejorar un módulo, SUBIR su mínimo.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

#: Mínimo combinado (líneas+ramas) por fichero, en %.
THRESHOLDS: dict[str, float] = {
    "ui/latency_probe.py": 55.0,
    "ui/docker_logs_dialog.py": 60.0,
    # music_artist/folder_dialog retirados en F2 (2026-12-27): la
    # biblioteca vive solo en MusicPage; sin fichero ya no hay umbral.
    "ui/series_dialog.py": 52.0,
    "ui/shortcuts_help_dialog.py": 85.0,
    "ui/update_dialog.py": 42.0,
    # Fase C (troceo de dioses): mínimos para los mixins nuevos mejor
    # cubiertos. Medido en CI (run 50795771635):
    # sessions 66,4 / next 52,0 / idle 45,9 / playback 57,1 /
    # appearance 60,0 (la varianza entre runners es grande
    # en idle/next: local daba ~71/~71); umbrales con ~10pt de margen
    # bajo lo medido en CI, como el resto.
    "ui/player_sessions.py": 58.0,
    "ui/player_next.py": 60.0,
    "ui/player_idle.py": 62.0,
    "ui/settings_tabs_playback.py": 47.0,
    "ui/settings_tabs_appearance.py": 48.0,
    # Fase 3 (2026-12): SingleInstanceTests en la suite rápida con
    # nombre de socket único por test (uuid); medido 81% combinado.
    "core/singleinstance.py": 60.0,
    # Fase 3-P0 (2026-12): tests directos nuevos (downloads_service,
    # mixins de Ocio, settings_tabs_vault). Medido en suite rápida:
    # downloads 76,0 / posters 52,3 / music 53,2 / send 52,9 /
    # workers 72,0 / settings_vault 81,8 (combinado líneas+ramas);
    # umbrales con margen para la varianza entre runners.
    "core/downloads_service.py": 60.0,
    "ui/ocio_posters.py": 40.0,
    # F1: ocio_music es ahora adaptador fino sobre MusicController
    # (medido 81,6 % combinado; el grueso va en music_controller).
    "ui/ocio_music.py": 65.0,
    "ui/ocio_send.py": 40.0,
    "ui/ocio_workers.py": 58.0,
    "ui/settings_tabs_vault.py": 65.0,
    # Fase 3-P1 (2026-12): player_tracks directo, pestañas
    # mantenimiento/general/actualizaciones y smoke de arranque.
    # Medido combinado: tracks 59,3 / maintenance 66,9 / general 78,1 /
    # updates 81,6 / about 55,7 (vía smoke + atribución en rápida).
    "ui/player_tracks.py": 45.0,
    # Auditoría 2026-12 (medido con --cov local): widget 54,6 /
    # overlay 43,9 / fullscreen 49,4 / pip 53,4 / bridge 41,5 /
    # ocio_tab 51,5 / scan 60,1 / history 65,9; umbral = medido - 10.
    "ui/player_widget.py": 44.0,
    "ui/player_overlay.py": 33.0,
    # Reproductor fases 0–3 (auditoría 2026-12-30): módulos nuevos puros
    # medidos con la suite rápida (combinado líneas+ramas) por encima del
    # 75–96 %; umbral conservador con margen para la varianza de CI.
    "core/media_chapters.py": 60.0,
    "core/playback_diagnostics.py": 80.0,
    "core/playback_state.py": 85.0,
    "core/resume_policy.py": 75.0,
    "core/library_move.py": 80.0,
    "ui/move_library_dialog.py": 75.0,
    "ui/player_osd_geometry.py": 85.0,
    "ui/seek_slider.py": 45.0,
    "ui/player_fullscreen.py": 39.0,
    "ui/player_pip.py": 43.0,
    "ui/ocio_tab.py": 41.0,
    "ui/ocio_player_bridge.py": 31.0,
    "ui/ocio_scan.py": 50.0,
    "ui/ocio_history.py": 55.0,
    "ui/settings_tabs_maintenance.py": 52.0,
    "ui/settings_tabs_general.py": 62.0,
    "ui/settings_tabs_updates.py": 65.0,
    "ui/about.py": 42.0,
    # Auditoría 2026-12-30 (segunda pasada): tests directos nuevos.
    # Medido con la suite rápida (combinado líneas+ramas): weather_widget
    # 84 / opencode_tab 69 / media_detail_dialog 79 / mouse_led 70 /
    # update_worker 91 / platform_utils 65; umbral = medido - ~14.
    "ui/player_chapters.py": 40.0,
    "ui/weather_widget.py": 70.0,
    "ui/opencode_tab.py": 55.0,
    "ui/media_detail_dialog.py": 65.0,
    "core/mouse_led.py": 55.0,
    "ui/update_worker.py": 75.0,
    "core/platform_utils.py": 50.0,
    # Auditoría 2026-12-23 (Fase 3): módulos de la biblioteca musical,
    # medidos con la suite rápida (combinado líneas+ramas):
    # music_cache 77,1 / music_covers 80,9 / music_mini_player 74,0 /
    # music_cover_downloader 62,6 / music_page 59,3 / music_tags 54,5 /
    # music_queue_panel 49,0. Umbrales con margen (varianza CI).
    "core/music_cache.py": 65.0,
    "ui/music_covers.py": 70.0,
    "ui/music_mini_player.py": 68.0,
    "core/music_cover_downloader.py": 60.0,
    "ui/music_page.py": 59.0,
    "core/music_tags.py": 45.0,
    "ui/music_queue_panel.py": 52.0,
    # Refactor F0-F4 (2026-12-27): registrados los módulos musicales
    # que escapaban al informe (medido suite rápida, combinado):
    # consts 100 / text 66,9 / parsing 67,4 / library 79,6 /
    # playlists 76,9 / scanner 59,7 / schema 89,6 /
    # queue_state 84,2 (suite dedicada nueva) / format 75,9 /
    # controller 60,1 (nuevo en F1). Subidos los tocados en F0-F3:
    # downloader 72,9 / page 70,1 / panel 66,0 / mini 80,1.
    # Umbrales con margen ~12pt (varianza entre runners).
    "core/music_consts.py": 80.0,
    "core/music_text.py": 55.0,
    "core/music_parsing.py": 55.0,
    "core/music_library.py": 65.0,
    "core/music_playlists.py": 62.0,
    "core/music_scanner.py": 48.0,
    "core/music_schema.py": 75.0,
    "ui/music_queue_state.py": 70.0,
    "ui/music_format.py": 62.0,
    "ui/music_controller.py": 49.0,
    # Monitor de procesos (2026-12-30): medido con los tests directos
    # nuevos (combinado líneas+ramas): process_actions 71 / process_model
    # 74 / process_worker 76 / process_manager_dialog 62; umbral con
    # margen para la varianza entre runners.
    "core/process_actions.py": 55.0,
    "ui/process_model.py": 58.0,
    "ui/process_worker.py": 58.0,
    "ui/process_manager_dialog.py": 50.0,
    # Auditoría 2026-12-30 (módulos nuevos sin umbral): medido con la
    # suite rápida (combinado líneas+ramas): media_poster_sources 77 /
    # scrobbler 78 / stream_gain 80 / textutils 74; umbral con margen.
    "core/media_poster_sources.py": 62.0,
    "core/scrobbler.py": 62.0,
    "core/stream_gain.py": 65.0,
    "core/textutils.py": 58.0,
}

#: Ficheros exentos del mínimo (con motivo; el ratchet del 1 % tampoco
#: les aplica). Sacar de aquí al cubrirlos en la suite rápida.
EXEMPT: dict[str, str] = {}

_COND_RE = re.compile(r"\((\d+)/(\d+)\)")


def _combined_pct(cls: ET.Element) -> float:
    total = covered = 0
    for line in cls.iter("line"):
        total += 1
        if int(line.get("hits") or 0) > 0:
            covered += 1
        cond = line.get("condition-coverage") or ""
        match = _COND_RE.search(cond)
        if match:
            covered += int(match.group(1))
            total += int(match.group(2))
    # Sin líneas ejecutables (p. ej. __init__.py de solo docstring):
    # nada que cubrir → 100 %, como reporta coverage (line-rate=1).
    return (100.0 * covered / total) if total else 100.0


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else Path("coverage.xml")
    if not path.is_file():
        print(f"check_file_coverage: no existe {path}", file=sys.stderr)
        return 1
    root = ET.parse(path).getroot()

    # El XML de coverage aplana core/ y ui/ en un paquete "." con
    # filename = basename (las fuentes van en <sources>). Los basename
    # con umbral/exención son únicos entre core/ y ui/ hoy; ante un
    # duplicado futuro se toma el MÍNIMO (el peor twin manda).
    by_basename: dict[str, float] = {}
    for cls in root.iter("class"):
        filename = Path(cls.get("filename") or "").name
        if not filename:
            continue
        rate = _combined_pct(cls)
        by_basename[filename] = min(rate, by_basename.get(filename, rate))

    def rate_of(full_key: str) -> float | None:
        return by_basename.get(Path(full_key).name)

    failures: list[str] = []
    for key in sorted(THRESHOLDS):
        rate = rate_of(key)
        if rate is None:
            failures.append(f"{key}: ausente del informe")
        elif rate < THRESHOLDS[key]:
            failures.append(f"{key}: {rate:.1f}% < mínimo {THRESHOLDS[key]:.0f}%")
    covered_basenames = {Path(k).name for k in (*THRESHOLDS, *EXEMPT)}
    for basename, rate in sorted(by_basename.items()):
        if basename in covered_basenames:
            continue
        if rate < 1.0:
            failures.append(f"{basename}: {rate:.1f}% (sin cobertura)")

    for key in sorted(THRESHOLDS):
        rate = rate_of(key)
        if rate is not None:
            print(f"  {rate:5.1f}%  {key}  (mínimo {THRESHOLDS[key]:.0f}%)")
    for key, why in sorted(EXEMPT.items()):
        print(f"  exento  {key}  ({why}: {rate_of(key) or 0.0:.1f}%)")
    if failures:
        print("check_file_coverage: INCUMPLIMIENTOS:", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print("check_file_coverage: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
