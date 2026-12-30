# ADR-001: Backend del reproductor de vídeo (QtMultimedia vs mpv)

- Fecha: 2026-12-30
- Estado: **ACEPTADA — NO-GO por ahora** (2026-12-30, decisión del operador
  tras completar el spike de la Fase 4; ver «Decisión»).
- Contexto: plan por fases del reproductor (`~/.opencode/plan/plan-reproductor-video-por-fases.md`), puerta de decisión de la Fase 4.

## Problema

QtMultimedia (backend actual) impone un techo funcional:

- No carga subtítulos externos (`.srt/.ass` junto al vídeo): solo se avisan.
- Sin capítulos (mitigado en Fase 3 con ffprobe), sin retardo de audio/subtítulos.
- Volumen >100 % vía hack con `pactl` (`core/stream_gain.py`, endurecido en Fase 0 con `LC_ALL=C`).
- Códecs dependientes del backend de la plataforma/paquete.

## Evidencia del spike (Fase 4, libmpv 0.37.0 vía ctypes, prototipo en `/tmp`, sin código de producción)

Entorno: X11 (`:0`), Qt 6.12 con ventana real (`wid`), NVIDIA EGL.

| Capacidad | Resultado |
| --- | --- |
| `mpv_create` + `mpv_initialize` embebido con `wid` en ventana Qt | ✅ rc=0; contexto GPU EGL creado |
| MKV multi-audio (2×AAC spa/eng) | ✅ `track-list/count=4`, cambio `aid` 1→2 |
| Subtítulo externo `.srt` con `sub-add … select` | ✅ pistas 4→5, `sid` seleccionado |
| Capítulos (MKV con capítulos) | ✅ `chapter-list/count=2` |
| Volumen 200 % (`volume-max=200`) | ✅ sin `pactl`, lectura 200 |
| `audio-delay` 0,5 s (set/get) | ✅ con el formato correcto (ver nota) |
| Wayland | ❌ **No probado** (sesión actual X11) |

Notas de integración descubiertas (coste real, no obvias):

1. **Locale**: `mpv_create` devuelve NULL si `LC_NUMERIC` no es `C`; Qt lo
   restablece al crear la app, hay que fijarlo justo antes de crear el handle.
2. **Formatos**: en esta libmpv, `MPV_FORMAT_DOUBLE=5` e `INT64=4` (verificado
   empíricamente; el 3 falla en propiedades escalares). Confiar en la cabecera
   instalada al integrar, no en memoria.
3. **Wayland**: `--wid` exige ventana X11. En Wayland la vía correcta es la
   **render-context API** de libmpv (contexto OpenGL compartido con Qt,
   callbacks de frame), bastante más compleja que este spike con `wid`.
   Alternativa pobre: ventana XWayland.
4. **Empaquetado**: `libmpv.so.2` ≈ 3 MB, pero sus dependencias transitivas en
   el sistema suman ~54 MB en ~230 bibliotecas (ffmpeg 60 del sistema ≠ el
   ffmpeg 63 que ya trae Qt). El delta real en el AppImage sería menor (muchas
   bases ya se empaquetan), pero es un coste de tamaño y licencias relevante.
5. **Superficie de API**: eventos y propiedades por poll/struct requieren un
   hilo despachador (`mpv_wait_event` + wakeup) para integrarse con el loop de
   Qt sin bloquear la UI.

## Alternativas

- **A. NO-GO por ahora**: mantener QtMultimedia, documentar límites
  (subtítulos externos y retardo A/V no disponibles), cerrar F4 y seguir con
  F6. Coste cero; se pierde la paridad con VLC/mpv en subs externos.
- **B. GO con `wid` (X11/XWayland)**: migración más simple; en Wayland puro la
  ventana iría por XWayland (si el compositor lo tiene desactivado, el vídeo
  no se vería embebido). Riesgo de regresión silenciosa por plataforma.
- **C. GO con render-context API**: integración correcta en X11 y Wayland,
  pero exige un segundo spike (contexto GL compartido, sincronización de
  frames, HiDPI) y eleva el coste de la Fase 5 por encima de lo estimado.

## Recomendación

**A (NO-GO por ahora)** salvo que los subtítulos externos sean un requisito
duro del producto: el spike demuestra que mpv embebido funciona en X11, pero
la vía correcta para Wayland (C) no está medida y el coste de empaquetado es
alto frente a un beneficio acotado (subs externos + retardo A/V), máxime cuando
Fase 3 ya cubre capítulos y el hack de volumen quedó endurecido.

## Decisión

**NO-GO por ahora (2026-12-30).** Se mantiene QtMultimedia como único backend
de vídeo; la Fase 5 (migración) no se ejecuta. Consecuencias aceptadas y
documentadas:

- Los subtítulos externos y el retardo de audio/subtítulos siguen sin
  soporte (el menú avisa de los externos; los capítulos sí funcionan vía
  ffprobe desde la Fase 3).
- El volumen >100 % sigue dependiendo de `pactl` en Linux/PipeWire
  (endurecido con locale C en la Fase 0).
- Para reabrir: nuevo spike con render-context API en sesión Wayland real y
  medición de delta de tamaño del AppImage; este ADR se supersede, no se
  edita en silencio.
