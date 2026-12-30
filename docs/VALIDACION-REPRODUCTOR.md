# Validación manual del reproductor de vídeo

Matriz de validación en equipos reales (la suite automática es offscreen y
no sustituye al compositor). Marcar cada fila con ✅/❌/N/A, fecha y equipo.

## Entornos

| Entorno | Sesión | Monitores | Resultado |
| --- | --- | --- | --- |
| Desarrollo (2026-12-30) | X11 (`xdpyinfo` :0) | 1 | Pendiente de pasada manual completa |
| Wayland (GNOME/KDE) | Wayland | 1 | Pendiente: verificar OSD top-level sin `X11BypassWindowManagerHint` |
| Multi-monitor | X11/Wayland | 2 | Pendiente: fullscreen en la pantalla de la ventana y OSD recolocada |

## Casos

| # | Caso | Esperado |
| --- | --- | --- |
| 1 | Abrir MKV multi-audio/multi-sub, menú de audio | Pista y dispositivo seleccionables en caliente |
| 2 | Subtítulo externo `.srt` junto al vídeo | Aviso «no cargado» en el menú de subtítulos |
| 3 | Entrar/salir de pantalla completa | Sin pausa ni pérdida de posición; OSD visible e inactiva al ratón |
| 4 | Mover la ventana FS entre monitores | Overlay/título/flash recolocados |
| 5 | Inactividad 3 s en FS | OSD y cursor se ocultan; reaparecen al mover |
| 6 | PiP al cambiar de pestaña/minimizar | Miniatura visible; geometría restaurada tras reiniciar la app |
| 7 | PiP con la pantalla guardada desconectada | Se reubica en una pantalla visible (no fuera de la vista) |
| 8 | Reanudar un vídeo de >1 h a mitad | Arranca en la posición guardada; guardado no se sobrescribe con 0 |
| 9 | Archivo corrupto / códec ausente | Error visible y salida de fullscreen; diagnóstico copiable en Ajustes |
| 10 | Volumen >100 % | Suena amplificado (PipeWire/PulseAudio); ≤100 % no toca `pactl` |
| 11 | Teclado solo: espacio, ←/→, ↑/↓, M, F, [, ] | Control completo; sliders anuncian valor («1:23 de 45:00», «85 %») |
| 12 | Gapless musical | Sin hueco entre temas ni parpadeo de carátula |

## Mediciones (2026-12-30, máquina de desarrollo X11, offscreen salvo indicación)

- Apertura de un clip 1080p real con `PlayerWidget.open_item`: ~8 ms hasta
  entregar el medio; `PlayingState` a los ~170 ms (backend FFmpeg de Qt).
- Sin warnings de transición de estado en abrir → reproducir → parar.
- Capítulos reales: MKV generado con 2 capítulos → `load_media_chapters`
  devuelve ambos (ffprobe del sistema).
- Spike mpv (ver ADR-001): embebido `wid` en ventana Qt/X11 OK; Wayland no
  medido (requiere render-context API).

## Notas por plataforma

- **X11**: las OSD top-level usan `X11BypassWindowManagerHint` (override-redirect)
  para quedar sobre el vídeo nativo.
- **Wayland**: `osd_window_flags("wayland")` omite ese hint (no existe en el
  protocolo); la visibilidad sigue siendo manual. Si un compositor no eleva la
  Tool window sobre el vídeo, es limitación documentada, no fallo silencioso:
  los controles embebidos siguen utilizables al salir de pantalla completa.
