# Registro de cambios de DevHub

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.0.0/).
La versión actual vive en `core/version.py`.

## [0.6.1] — 2027-01-01

- **Corregido: botones ⤢ (volver) y ✕ (cerrar) de la miniatura PiP.**
  `OcioHostAttrs` declaraba stubs no-op de `_on_pip_restore_requested`
  y `_on_pip_close_requested` que sombreaban en el MRO a
  `OcioPipMixin`; al minimizar un vídeo la pausa funcionaba, pero
  restaurar y cerrar no hacían nada. Los stubs pasan a existir solo
  para el chequeo estático (`TYPE_CHECKING`) y se añade test de
  regresión en `tests/test_player_pip.py`.

## [0.6.0] — 2027-01-01

- **Dashboard: más métricas del sistema y pausa automática.** La
  tarjeta RAM muestra swap; la de disco, tasas agregadas de
  lectura/escritura (L/E MB/s); la de CPU añade barras de uso por
  núcleo; Red muestra interfaz activa e IP local. `MetricsCollector`
  publica `swap_*`, `cpu_per_core`, `disk.read_bps/write_bps` y
  `net.interface/ipv4` (IP con caché de 30 s). `MonitorThread`
  incorpora `set_inactive()`: suspende el muestreo cuando el Dashboard
  no está visible (otra pestaña, ventana minimizada/oculta o en
  bandeja) salvo que el Administrador de procesos esté abierto, se
  combina con el modo cine y se reanuda al volver. Tests nuevos en
  `tests/test_dashboard_metrics.py` y captura actualizada.
- **Dashboard: monitor de procesos y Administrador de procesos.** El
  panel «Procesos» sustituye al «Top 3» por una tabla compacta
  ordenable (CPU/RAM) con filtro por nombre/PID/usuario, selección
  múltiple, menú contextual y botón «Terminar»; «Administrador» abre una
  ventana no modal con la lista completa (Proceso, PID, CPU %, RAM,
  RAM %, Usuario, Estado, Hilos, GPU) que se actualiza con el mismo
  snapshot del monitor. `MetricsCollector` hace un solo escaneo por
  tick que alimenta `processes` (además de `top_cpu`/`top_ram`
  compatibles) con usuario cacheado por PID, estado, hilos,
  `create_time`, % RAM y VRAM por proceso. `core/process_actions.py`
  ejecuta cierre ordenado (SIGTERM/terminate) y, si el proceso no
  responde en ~3 s, ofrece «Forzar cierre» (kill) en un `QThread`;
  bloquea DevHub, su árbol de lanzadores y PID de sistema, y valida
  `create_time`/nombre para evitar matar otro proceso si el PID fue
  reutilizado. Tests nuevos de acciones, modelo/proxy, panel,
  controlador y worker; captura del Dashboard actualizada.
- **Mejoras de la auditoría del 2026-12-30 (backlog).** Tests directos
  nuevos para `WeatherWidget`, `OpencodeTab` (puros, workers y render),
  `MediaDetailDialog`, `core.mouse_led` (parsers, discovery y governor),
  `UpdateController` y `core.platform_utils`: la cobertura combinada
  sube de 64,9 % a 66,7 % (ratchet global 64→66 y mínimos por fichero
  para esos módulos). El subsistema de capítulos de `PlayerWidget` se
  extrae a `ui/player_chapters.py` (mixin `PlayerChaptersMixin`, mismo
  patrón que PiP/idle/tracks): `player_widget.py` baja de ~4050 a ~3870
  líneas sin cambiar la API. `THIRD-PARTY-NOTICES.md` detalla las
  obligaciones de distribución de `mutagen` (GPL-2.0-or-later) en
  binarios y que puede retirarse del bundle (opcional en runtime).
- **Correcciones de la auditoría del 2026-12-30 (segunda pasada).**
  `ImagePipelineService._check_drained` lee `activeThreadCount()` una
  sola vez por chequeo (la doble lectura dejaba una ventana TOCTOU en
  la que el último hilo salía entre ambas y `drained` no se emitía
  nunca: parada de cierre y test intermitente); `move_to_library` ya no
  usa `shutil.move` (que borraba el origen antes de publicar el
  destino): prepara un temporal con enlace duro o `copy2` según el FS,
  publica con nombre único y solo entonces borra el origen, así un
  fallo al publicar deja el original intacto; la ganancia de stream
  >100 % se aplica en un hilo daemon (`apply_stream_gain_async`, con
  coalescing del último porcentaje y reversión a <=100 si el usuario
  baja el volumen mientras una ganancia está en vuelo) en vez de lanzar
  `pactl` en el hilo de UI; la caché de pósters públicos (`media_poster_sources.json`) se
  usa también cuando hay `on_request` (flujo con clave TMDB); se limpian
  el import duplicado y los comentarios de volumen de `player_widget`;
  se documentan los pins de desarrollo sin hashes; se actualizan
  comentarios obsoletos (Python 3.10→3.12) y el ratchet de cobertura
  global sube de 60 % a 64 % (medido 64,91 % en la suite rápida).
- **Portadas sin clave TMDB (IMDb/TVmaze).** Si no hay clave en la
  bóveda o TMDB no devuelve resultado/póster, «Descargar portadas» y
  «Re-descargar póster» buscan la carátula en fuentes públicas sin API
  key: sugerencias de IMDb para películas y series y TVmaze como
  respaldo de series. Allowlist de hosts/CDN, HTTPS estricto, lectura
  acotada con deadline, firma de imagen, caché positiva/negativa en
  `media_poster_sources.json` y las mismas puertas de bóveda/cancelación
  cuando hay sesión TMDB. Sin dependencias nuevas.
- **Correcciones de la auditoría del 2026-12-30.** El worker de «Mover
  a la biblioteca» entra en el apagado ordenado y en el bloqueo de
  copias concurrentes; el diagnóstico del reproductor redacta rutas y
  URLs; `move_to_library` usa un temporal único, limpia parciales y
  conserva permisos; `ffprobe` de capítulos tiene timeout, cancelación
  y ruta normalizada; se añaden umbrales de cobertura para los módulos
  nuevos y se alinean CONTRIBUTING/AGENTS/CI/manifiesto.
- **Mover a la biblioteca: botón siempre disponible para vídeo,
  ficha de detalle y destino elegible.** El botón aparece en los
  controles del reproductor (también en pantalla completa y con
  archivos ya dentro de la biblioteca) y como «Mover archivo a…» en la
  ficha de detalle de cualquier vídeo local (p. ej. «Continuar viendo»
  tras abrir con DevHub); al pulsarlo pregunta Películas o Series (con
  sus rutas configuradas), y si se elige Serie permite escoger/editar la
  serie y la temporada, inferidas del nombre del archivo (`S01E02`,
  `2x03`, capítulos…), mostrando la ruta final. El historial y el
  reproductor se migran al tipo elegido.
- **Reproductor: plan por fases 0–3 y decisión de backend (ADR-001).**
  Indicador flotante de porcentaje al mover el volumen, menú único de
  audio (pista + dispositivo), accesibilidad de los sliders (seek y
  volumen anuncian su valor), máquina de estados consultiva y política
  de reanudación en `core/` con errores visibles y diagnóstico copiable
  sin rutas, geometría OSD pura testeada y flags por plataforma
  (Wayland sin bypass X11), clamp de la PiP a pantallas actuales,
  capítulos ffprobe con marcas y salto entre capítulos, siguiente vídeo
  de la carpeta, temporizador de apagado, aviso de reanudación con
  «empezar desde el principio» y ayuda con `?`. Suite nueva `slow` con
  backend real y clips ffmpeg. El spike de mpv (Fase 4) funciona en X11
  pero se decide **NO-GO por ahora** (Wayland exigiría render-context
  API y el empaquetado crece mucho): se mantiene QtMultimedia y las
  limitaciones quedan en `docs/adr/ADR-001-backend-reproductor.md`.
- **«Abrir con DevHub» entra en Continuar viendo y puede moverse a la
  biblioteca.** Los archivos abiertos desde el explorador (fuera de las
  carpetas escaneadas) quedaban a medias sin aparecer en «Continuar
  viendo» del Inicio: ahora sus registros en progreso del historial
  alimentan esa fila (sin duplicar biblioteca/descargadas). Además, el
  reproductor muestra el botón *Mover a la biblioteca* cuando el vídeo
  en curso está fuera de las carpetas configuradas: mueve el archivo en
  segundo plano, migra el historial conservando el progreso, reapunta
  la reproducción sin reiniciarla y reescanea la biblioteca.

- **Música (gapless): la cabecera Now Playing ya cambia con la canción.**
  Al intercambiar el reproductor gemelo no se refrescaban título,
  artista, álbum ni carátula (seguía la canción anterior hasta
  redimensionar la ventana) y la velocidad elegida no viajaba al tema
  precargado. Ahora el swap refresca cabecera, pistas y botones, y la
  tasa se sincroniza al gemelo. La velocidad de reproducción además
  deja QSettings y se persiste en `media.playback_rate` (con lectura
  legacy de migración); si hay subtítulos laterales `.srt/.ass` junto
  al vídeo, el menú de pistas avisa de que no se cargan en vez de
  parecer que no existen.
- **Música: reproducción sin cortes (gapless) y cola contextual.**
  Doble reproductor gemelo con precarga e intercambio sin silencio
  entre pistas, cola contextual (reproducir álbum, artista o
  colección), arrastre para reordenar y persistencia de la cola; la
  cabecera Now Playing, pistas, botones y velocidad se refrescan al
  cambiar de tema.
- **Música: scrobbling opcional a ListenBrainz y playlists editables.**
  El token de ListenBrainz se guarda cifrado en la bóveda; los envíos
  (`playing_now` y escuchas) pasan por una cola persistente con
  reintentos en un hilo daemon (la red nunca bloquea la reproducción).
  Las listas `.m3u/.m3u8` de la biblioteca se pueden crear, renombrar
  y borrar desde la página de Música. Ambas funciones son opt-in.
- **Actividad: lectura de sesiones de OpenCode V2.** El origen de datos
  reconoce el esquema nuevo (`session_v2`/`session_part`) además del
  clásico, para seguir mostrando sesiones y tareas sin prompts ni
  transcripciones.
- **Volumen del reproductor hasta 200 %.** Qt limita su volumen al
  100 %, así que DevHub sonaba más bajo que VLC (que amplifica en
  software hasta 125 % por defecto). En Linux/PipeWire el exceso
  sobre 100 % se aplica ahora como ganancia del stream del proceso
  (`core/stream_gain.py`, vía `pactl`); en otros sistemas el máximo
  sigue siendo 100 %. El slider y el volumen inicial de Ajustes
  llegan a 200 %.
- **Interno (auditoría 2026-12, sin cambio visible):** el refactor de
  música y el soporte OpenCode V2 quedan commiteados por capas; los
  `except: pass` silenciosos de Ocio/player/música ahora loguean (S110:
  61 → 2, solo el CLI temprano); ruff S bloqueante en `core`+`ui` y
  mypy en verde en todo `ui/` (contratos de host para los mixins);
  retirada del contenedor legacy `main_tabs` de Ocio y de los
  re-export `pw.*` del reproductor; la migración de la velocidad
  legacy (QSettings) ya se aplica de verdad.

- **Música (mini-barra duplicada al volver a Ocio): corregido.** Al
  cambiar de pestaña escuchando música, la mini-barra global no debe
  verse junto al transporte Now Playing al regresar a Ocio (quedaba
  resto de la pestaña anterior, sobre todo en pausa, cuando no hay
  pushes nuevos que refresquen el estado). Ahora la exclusión se
  reevalúa en vivo (pestaña actual + página real del stack de Ocio,
  no la foto guardada), la foto se aplica sin auto-mostrar ni un tick
  cuando toca ocultar y se repinta la franja liberada; salir del modo
  compacto ya no resucita la mini, «Abrir reproductor» desde la mini
  aterriza en la pestaña Ocio y la PiP musical se retira al volver
  según la pestaña viva. Tests de regresión del round-trip en pausa,
  la foto vieja, la salida de compacto y el expand.

## [0.5.0] — 2026-12-24

- **CI (publicación automática de releases):** empujar un tag `vX.Y.Z`
  publica la Release directamente (sin borrador) cuando la suite
  rápida de ambos sistemas y ambos builds pasan en el mismo run;
  `publish` sigue exigiendo firma Ed25519 válida y ahora verifica
  antes de firmar que la clave del secret coincide con la pública
  fijada en `core/updater.py`. El despacho manual con `publish=yes`
  queda como rescate para re-publicar un tag ya empujado.
- **Ajustes → Reproducción reorganizada y ampliada (A–G).** El tab se
  agrupa en «Vídeo y episodios», «Música», «Pantalla y sistema» y
  «Audio», y suma siete preferencias nuevas, todas con los valores
  históricos por defecto: reanudar vídeos donde se dejaron
  (`media.video_resume`), segundos de cuenta atrás del siguiente
  episodio —0 = inmediato— (`media.autoplay_countdown_seconds`),
  salto rápido ± configurable 5–60 s (`media.skip_interval_seconds`),
  volumen al abrir el reproductor (`media.volume`, ahora también
  desde Ajustes), inhibición de bloqueo/suspensión en modo
  pantalla-completa/reproduciendo/nunca (`media.idle_inhibit_mode`),
  idioma preferido de audio y subtítulos al cargar
  (`media.audio_language` / `media.subtitle_preference`) y porcentaje
  para considerar algo terminado al reabrirlo
  (`media.finished_threshold_percent`). Cambios aplicados en caliente
  cuando el reproductor está abierto.
- **Ocio: PiP automática al salir de la pestaña.** Con un vídeo en
  reproducción, cambiar a Dashboard, Actividad o Bóveda muestra la
  misma miniatura flotante que al minimizar la ventana (arrastrable,
  rueda para cambiar el tamaño, ⤢ para volver a Ocio, ✕ para pausar y
  cerrar); al regresar a Ocio el vídeo vuelve embebido sin pausa.
  Restaurar la ventana fuera de Ocio ya no retira la miniatura. La
  música no cambia (sigue con la mini-barra global en todas las
  pestañas) y pausado/parado no abre miniatura. Controlada por la
  preferencia existente `media.player_pip` (Ajustes → Reproducción).
- **Auditoría completa 2026-12-23 (fases 0–5).**
  - *Seguridad:* las carátulas de música se descargan con allowlist
    HTTPS (*.mzstatic.com/*.dzcdn.net) y deadline total vía
    `core/http_body.py` (antes: `urlopen` crudo con URLs de terceros);
    títulos/sinopsis/tareas de TMDB y OpenCode se renderizan como
    texto plano (sin rich-text Qt) con tooltips escapados;
    `requirements.txt` lleva los hashes SHA256 de PyPI y los bundles
    instalan con `--require-hashes`; los repos APT del AppImage pasan
    a HTTPS; `pip-audit` es bloqueante en CI; el IPC de instancia
    única acota buffer/línea; `APPIMAGE` se valida (fichero `.AppImage`
    existente) y el `Exec=` de autostart usa quoting Desktop-Entry;
    escritores de música sobre la escritura atómica canónica con
    topes de lectura (caché, tags, playlists, tasks, caché OpenCode,
    decodificación de imágenes); la bóveda limita intentos de
    desbloqueo (5 por apertura) y diferimientos del autolock en cine.
  - *Rendimiento:* desbloqueo/creación de la bóveda en un hilo worker
    (PBKDF2 fuera de la UI), las tarjetas de las rejillas legacy usan
    el pipeline de imágenes, soltar carpetas se expande en un worker,
    el micro-EQ del mini-player solo corre en reproducción, y
    `PlayerWidget` se importa perezoso en el primer uso.
  - *Calidad:* `mypy core` pasa a 0 errores (bloqueante en CI; `ui/`
    sigue informativo), Ruff-S bloqueante para los módulos `core/`
    limpios, ratchet de cobertura 56→60 con mínimos por fichero para
    los módulos musicales, y `make check` incluye lint-s-clean y
    typecheck.
  - *Accesibilidad:* foco visible en botones (QSS base y alto
    contraste), nombres accesibles en titlebar/OSD/estadísticas, la
    ayuda F1 lista también los atajos de Ocio y del reproductor, y
    test de contraste WCAG AA para los tokens de texto.
  - *Empaquetado/docs:* los bundles incluyen todas las licencias de
    terceros (`licenses/*.txt`); corrección importante — **mutagen es
    GPL-2.0-or-later, no MIT** como constaba — en avisos, manifiesto,
    BUILDING y README; `*.gif` como binario en `.gitattributes`;
    nuevos `CONTRIBUTING.md` y plantilla de PR.
- **Música (Ocio): tags reales, organización nueva y página dedicada.**
  El escáner lee por fin las etiquetas de los ficheros
  (`core/music_tags.py` con mutagen opcional, degradación total sin él:
  artista/álbum/año/nº de pista/disco/género/duración y portada
  embebida extraída a `DATA_DIR/music_covers`), con prioridad
  tags > nombre de archivo > carpeta. La biblioteca se reorganiza en
  **cantantes reales** (normalización v2: `Andy & Lucas` == `Andy y
  lucas`, sin feat.), **colecciones** de género (Dance, Bachata,
  Reggaeton… dejan de ser «cantantes») con las playlists `.m3u` del
  disco importadas, **álbumes** fusionando `CD1/CD2` y reagrupando por
  álbum de tags entre carpetas, y nombres de álbum limpios (sin año
  inicial ni basura de release). La pestaña Música es ahora una página
  propia (`ui/music_page.py`): sub-vistas Cantantes/Álbumes/Canciones/
  Colecciones, búsqueda local, ordenación (A–Z, más canciones/álbumes,
  escuchados hace poco), totales y duración, tarjetas cuadradas 1:1
  con iniciales si no hay portada, y páginas en línea de cantante y de
  álbum con migas y portada grande (se jubilan las fichas modales
  encadenadas, que quedan de respaldo). El Inicio gana la fila
  «Tu música» y «Continuar viendo» incluye cantantes a medias; la cola
  muestra portada y duración y se reordena arrastrando. Sin mover ni
  renombrar ningún fichero: todo es organización virtual.
  Correcciones de la re-auditoría posterior: orden correcto al
  fusionar CD1/CD2 (nº de disco desde la carpeta), alias MP4
  (`©art/trkn`), colecciones por token («verano 2011») sin tragarse
  artistas reales, artista resuelto visible en la vista Canciones y
  su buscador, listas de detalle también con Enter, portada embebida
  memoizada por álbum (no por carpeta), año de carpeta como reserva y
  deduplicado al fusionar el mismo disco desde carpetas duplicadas, y
  unificación de cantantes partidos por grafía o sufijos basura
  («Kiko & Shara»/«KiKo Y SaRa», «Camela - [EMG]», «Pinpinela», tags
  intercambiadas artista↔álbum) en una sola discografía. Además, el
  diálogo «Descargar portadas» (Ajustes/Ocio) gana la categoría
  **Música**: descarga las carátulas que faltan de los álbumes desde
  Deezer (con iTunes de respaldo y reintentos, sin clave TMDB),
  buscando por el álbum real de las tags de las canciones y con
  rescate por año de lanzamiento; el escaneo las aplica como respaldo.
- **Música (Ocio): mini-reproductor global, vista compacta y cola
  completa.** Nueva mini-barra musical bajo las pestañas principales
  (visible en Dashboard, Bóveda y Ocio mientras suena música, con
  carátula, anterior/play/siguiente, seek, volumen, shuffle/repeat y
  botón de cola), modo compacto estilo Winamp con un botón (ventana
  pequeña redimensionable con memoria de tamaño: portada miniatura,
  tiempos, transporte con stop y lista de reproducción siempre visible;
  soltar ficheros/carpetas de audio sobre ella los añade a la cola),
  barra Now
  Playing en la página del reproductor (carátula en vez del rectángulo
  de vídeo, sin pantalla completa ni OSD de vídeo, botón Minimizar que
  sigue sonando) y panel de cola no modal (saltar/quitar/limpiar).
  **Bug corregido:** la cola musical no avanzaba sola —al terminar una
  canción había que pulsar «siguiente episodio»— (`_advance_music_queue`
  no tenía llamantes y el autoplay estaba capado a series); ahora hay
  avance automático con modos repeat (off/toda/una) y shuffle
  (`media.music_repeat/music_shuffle`), anterior musical (reinicia el
  tema si llevas >3 s), canciones siempre desde 0:00 salvo
  `media.music_resume`, atajos `Ctrl+Alt+Espacio/←/→` y teclas
  multimedia del sistema para música. Nuevas preferencias en Ajustes →
  Reproducción (mini-barra, shuffle, repeat, reanudar) aplicadas en
  caliente; de paso, refrescar esa pestaña ya no persiste valores
  (señales bloqueadas durante el refresh).
- **Ajustes (Fase 0): nuevo toggle «Apagar el LED del ratón en pantalla
  completa»** en Ajustes → Reproducción
  (`media.mouse_led_off_in_fullscreen`, activado por defecto): hasta
  ahora el apagado del LED del G203 en pantalla completa solo podía
  desactivarse con `DEVHUB_NO_MOUSE_LED=1`. El cambio se aplica en
  caliente (a media reproducción restaura/apaga al momento) y con la
  opción desactivada jamás se toca el hardware —ni se pide la
  contraseña de la regla udev en Linux—; la variable de entorno
  conserva la precedencia como kill-switch. **Bug corregido:** la
  sonda de latencia de Ajustes → Panel no podía activarse por primera
  vez (el campo Host quedaba deshabilitado con la sonda apagada pero
  se exigía un host para activarla); ahora host y puerto son siempre
  editables y al activar se guardan host+puerto+enabled en una sola
  escritura.
- **Ajustes (controles muertos): eliminados y cableado.** Fuera tres
  controles sin lector: «Descargar portadas desde TMDB» (Biblioteca;
  la descarga es manual y el opt-in real es la clave TMDB),
  «Historial conservado» (Reproducción; el tope real es 5000 en disco
  + paginación de 50) y «Sondeo de tareas» (General → Avanzado; no
  existe poller en Actividad). Sus claves (`media.download_posters`,
  `media.history_limit`, `task_poll_interval_ms`) desaparecen de
  `DEFAULT_CONFIG`/`update_media_preferences`; las claves viejas en
  `config.json` quedan inertes. En cambio «Límite de tareas»
  (`task_history_limit`) ahora sí se aplica: `bin/devhub-task` y
  `bin/devhub-notify` pasan el valor de config (saneado 50–5000,
  fallback 500) a `TaskManager`, que poda las completadas más
  antiguas al escribir.
- **Auditoría 2026-12, seguimiento P0/P1 (CI Windows + hardening):** los
  jobs `test-fast/slow-windows` instalan ahora `requirements-dev.txt`
  completo (antes solo `pytest` a mano: la colección fallaba en limpio
  por el import incondicional de `hypothesis` y habría bloqueado la
  publicación) y los `cache-dependency-path` incluyen ambos ficheros.
  Lecturas de restore/preview/rollback de la bóveda acotadas a
  `MAX_ENVELOPE_BYTES+1` con rechazo explícito si exceden (antes
  `read_bytes()` cargaba el fichero entero). La instalación udev copia
  los bytes verificados desde un temporal privado `mkstemp` (cierra el
  TOCTOU entre verificación y `pkexec install`). Temporales predecibles
  migrados al patrón canónico: caché de Novedades TMDB y autostart vía
  `core/atomic_write`, `.part` del updater vía `mkstemp` O_EXCL, y log
  de diagnóstico del ratón con `O_NOFOLLOW`/`0600`. Mínimo de contraseña
  maestra 8 → **12 caracteres solo al crear** (las bóvedas legacy de
  8–11 siguen desbloqueando; el diálogo ya no aplica el mínimo a
  desbloquear).
- **Auditoría 2026-12, Fase 0 (guardarraíles):** `Makefile` con targets
  `test-fast/lint/typecheck/env-check/metrics/audit`, `.pre-commit-config.yaml`
  (ruff 0.17.8), `scripts/check_env_sync.py` (falla si el venv no coincide
  con los pins de `requirements*.txt`) y `scripts/audit_metrics.py` (baseline
  reproducible de `except Exception`/ratchet BLE001/tamaños/cobertura). CI:
  pasos informativos nuevos ruff `S` y `pip-audit==2.7.3`.
- **Auditoría 2026-12, Fase 1 (seguridad):** autolock de la bóveda
  **activado por defecto a 10 min** (`AUTOLOCK_DEFAULT_ENABLED`; las configs
  existentes sin la clave adoptan el nuevo default, opt-out en Ajustes →
  Bóveda); bloquear/cerrar ya **no destruye contenido ajeno del
  portapapeles** (solo se limpia si sigue siendo la copia de la Bóveda);
  la regla udev del ratón se instala con `pkexec install` + `udevadm`
  con argv fijo, **sin `sh -c`** (se conserva la verificación byte a byte
  y el rechazo de symlinks); el updater solo añade bit ejecutable al
  propietario; `core/opencode_source.py` valida columnas/orden/tablas
  interpoladas en SQL contra allowlists cerradas (`_is_safe_select`).
- **Auditoría 2026-12, Fase 2 (oleada player):** `ui/player_widget.py`,
  `ui/player_overlay.py` y `ui/player_helpers.py` salen del ratchet BLE001
  (también `ui/player_time.py`, sin capturas): los 247 `except Exception: pass`
  silenciosos pasan a `logger.debug` + `# noqa: BLE001` justificado (patrón
  B1: *nunca lanza: fallback documentado + log*), y los cuerpos con fallback
  sin log ganan su línea de debug. `player_overlay`/`player_helpers` estrenan
  logger. Silenciosos totales: 686 → 439 (`scripts/audit_metrics.py`).
- **Auditoría 2026-12, Fase 2 (oleada dashboard/main_window):**
  `ui/dashboard_tab.py` y `ui/main_window.py` salen del ratchet BLE001 con
  logger propio nuevo (`logging.getLogger(__name__)`): 141 silenciosos
  convertidos a `logger.debug` + `noqa` justificado (patrón B1). Totales:
  silenciosos 439 → 298, entradas del ratchet 71 → 69.
- **Auditoría 2026-12, Fase 2 (oleada 2C-UI):** toda la UI fuera del ratchet
  BLE001 (44 entradas retiradas de `pyproject.toml`): 29 módulos transformados
  con el patrón B1 (logger propio nuevo donde faltaba: *log debug + noqa
  justificado*, incluidos los anidados en segunda pasada) y 15 ya limpios
  (sin capturas o con noqa completo). Silenciosos restantes: 94, todos en
  `core/`/`main.py` (oleada 2C-core). Quedan en el ratchet solo
  `tests/*`, `main.py` y los módulos `core/*` pendientes.
- **Auditoría 2026-12, Fase 2 (oleada 2C-core, cierre de Fase 2):** los 22
  módulos `core/` restantes y `main.py` transformados con el patrón B1
  (logger propio donde faltaba, respetando `_logger`/`logger` existentes;
  en `main.py` los sitios de `_cli_early_exit` llevan solo `noqa` —sin
  logger en scope— y en `tmdb_legacy_migration` el debug va **sin repr de
  la excepción** por el contrato «ningún log incluye la clave»). Ratchet
  BLE001 retirado de todo producción: solo quedan `tests/*` (exentos a
  propósito) y el `E402` documentado de `tmdb_legacy_migration`. Silenciosos
  `except: pass` restantes: 5, todos con `noqa` específico justificado
  (`core/migration.py` ACL, `tmdb_worker_registry` cancelación,
  `update_worker` caché, `main.py` CLI temprano; `scripts/audit_metrics.py`).
- **Auditoría 2026-12, Fase 3-P0 (tests de los huecos):** nuevos
  `tests/test_downloads_service.py` (27 tests; `downloads_service`
  38% → 76% combinado), `tests/test_ocio_mixins.py` (42 tests directos
  de posters/music/send/workers: 9%/10%/18%/28% → 52%/53%/53%/72%) y
  `tests/test_settings_vault.py` (11 tests; 41% → 82%).
  `SingleInstanceTests` pasa a la suite rápida con nombre de socket
  único por test (uuid, sin colisión xdist; `singleinstance` 0% → 81%
  en el gate rápido) y `test_about_attribution` se reclasifica a rápida
  (lógica pura, sin spawn/ffmpeg). Umbrales por fichero nuevos en
  `scripts/check_file_coverage.py`. **Bug real cazado por el test
  nuevo:** `_advance_music_queue` usaba `pos or -1`, que convertía la
  posición 0 en −1 y repetía la primera pista al avanzar; corregido a
  centinela solo ante `None` (`ui/ocio_music.py`).
- **Auditoría 2026-12, Fase 3-P1 (tests restantes):** smoke de arranque
  (`tests/test_app_startup_smoke.py`, MainWindow real con las 4 pestañas
  en la suite rápida); piloto **property-based** con `hypothesis==6.131.0`
  (`tests/test_property_pilots.py`: sanitizers de config nunca lanzan y
  cumplen rangos, parseo de nombres nunca lanza con año plausible,
  `parse_envelope_dict` fail-closed —incl. 3 tests quirúrgicos que
  cazó mutmut: kind por defecto, token vacío y salt base64 inválido—);
  tests directos de `ui/player_tracks.py` (18,6% → 59,3% combinado,
  backend fake), `settings_tabs_maintenance` (27% → 66,9%),
  `settings_tabs_general` (→ 78,1%) y `settings_tabs_updates` (→ 81,6%),
  con umbrales nuevos en `scripts/check_file_coverage.py`. Piloto
  **mutation** (`mutmut==3.10.0`, `[tool.mutmut]` acotado a
  `core/vault_envelope.py`): 115 mutantes, 75 muertos (65,2%); el resto
  son casi todos textos de error. **Aislamiento:** los refresh directos
  de Ajustes emitían toggles que escribían en la config real del host
  (y `test_notifications_backend` dependía de ella): refresh envueltos
  en fake `update_config`, `setValue` con señales bloqueadas y
  `load_config` mockeado en notifications; verificado que la suite ya
  no toca `~/.config/devhub/config.json`. Cobertura global 60,3% → 61,9%.
- **Auditoría 2026-12, Fase 4 (corte a CPython 3.12):** el bundle deja
  Python 3.10 (EOL) — AppImage con CPython **3.12.16 standalone**
  (python-build-standalone 20261215, fijado por URL+SHA256 en la receta;
  GLIBC máximo 2.34 < 2.35: la compatibilidad Mint 21/Ubuntu 22.04 se
  conserva), CI completo en 3.12 (`release.yml`/`slow-weekly.yml`,
  validaciones del bundle a `python3.12`), `requires-python>=3.12`,
  ruff `py312`, mypy 3.12, docs sincronizadas (BUILDING/manifiesto/
  notices con la procedencia PSF del standalone). PySide6 sigue en
  **6.12.1** (última publicada; la PoC corregida pasa ×3 en cp312 y el
  tope `<6.13` se mantiene). `tests/test_placeholder_stress.py` retirado
  (documentaba el bug cp310, ya inaplicable). Verificado con build real
  del AppImage en Docker Jammy (extracción + arranque offscreen OK);
  la validación formal es el primer CI tras publicar. Pendiente tras
  ese CI: retirar `os._exit` de `main.py` (Fase 4b).
- **Dependencias (Dependabot, 9 PRs mergeados):** `cryptography`
  50.0.2 → 51.0.1 (probado con la suite de bóveda/actualizador;
  manifiesto y tablas de distribución sincronizados, hash PyPI de
  la rueda cp39/manylinux_2_34 actualizado), `ruff` 0.14.10 → 0.17.8
  (limpio), `mypy` 1.19.1 → 2.5.0 (66 errores en core; eran 67),
  `setuptools` (build-system) ≥61 → ≥84.2.1, y actions de CI
  fijadas por SHA: checkout 5→7.0.1, setup-python 5.6→7.1.0,
  upload-artifact 4→7.0.2, download-artifact 4→8.0.2,
  action-gh-release 2→3.0.6 (inputs verificados contra el
  `action.yml` de cada versión destino).
- **Troceo de dioses (Fase C):** `SettingsDialog` (3.993 → ~670 líneas),
  `PlayerWidget` (5.126 → ~2.700) y `OcioTab` (5.436 → ~2.000) pasan a
  componerse por mixins extraídos tal cual a módulos por subsistema:
  `ui/settings_tabs_*.py` (una por pestaña, con su trozo de
  `_refresh_from_config`), `ui/player_sessions.py`,
  `player_next.py`, `player_idle.py`, `player_tracks.py`,
  `player_fullscreen.py`, y `ui/ocio_scan.py`, `ocio_music.py`,
  `ocio_posters.py`, `ocio_send.py`, `ocio_history.py`,
  `ocio_player_bridge.py`. Sin cambios de comportamiento: misma API
  pública, mismos nombres privados (re-exports + namespace de logger),
  targets de `mock.patch` reorientados a los módulos dueños en tres
  ficheros de tests. Descompuestos además `OcioTab._build_ui`
  (364 líneas → helpers por bloque) y `PlayerWidget.eventFilter`
  (227 → 7 helpers `_ef_*`). Suite rápida: 1.112 en verde por oleada.
- **Auditoría 2026-12, Fase 2 (oleada 4, wrappers Qt):** movidos
  `core/update_worker.py` → `ui/update_worker.py` y
  `core/tmdb_worker_registry.py` → `ui/tmdb_worker_registry.py`
  (QObject/QTimer puros); extraído `DockerActionWorker` de
  `core/docker_actions.py` a `ui/docker_worker.py` (la validación
  de nombres y el subprocess acotado quedan en `core`, como
  `ACTIONS` público). `core/` baja a 45 módulos y a 7 con import
  Qt top-level (quedan `media_manager`, `monitor`,
  `poster_downloader`, `music_manager`, `image_pipeline`,
  `updater` y `singleinstance`, infraestructura Qt legítima).
- **Rendimiento (S2, re-auditoría):** los guardados de progreso del
  reproductor ya no reescriben el historial en el hilo GUI cada ≥7 s
  (~28 ms con 5000 entradas). `MediaManager.queue_mark_watched`
  encola en orden (sin fusionar: fusionar rompía la protección
  anti-vacío) y un worker daemon aplica el lote con un solo
  rewrite+fsync; `_history_records` (base de toda lectura) hace
  flush previo, igual que delete/clear/restore y el `cleanup` de
  OcioTab. El guardado manual «Marcar como visto» sigue síncrono.
- **Rendimiento (S1, re-auditoría):** `get_history` ya no paga
  `Path.resolve()`+SHA-1 por registro en cada llamada — `_stable_id`
  cachea por cadena (lru 8192) y el overlay TMDB se aplica solo
  sobre el tramo tras ordenar/recortar. Medido con 5000 entradas:
  `get_history(200)` ~160→13 ms (caliente), `get_history(5000)`
  ~157→41 ms. Nuevo `MediaManager.history_paths()` barato (solo
  rutas) para las marcas de visto de Ocio (~10 ms frente a ~157 ms).
- **Auditoría 2026-12, Fase 2 (oleada 3):** movido
  `core/weather_cache.py` → `ui/weather_cache.py` (wrapper Qt puro;
  `core/` queda con 10 módulos con import Qt top-level); eliminado
  dead code verificado sin referencias: `GenreChip`,
  `MediaCardDelegate`, `KpiChip`, `StatStrip`, `FilterPanel`,
  `OpencodeTopZone`, `PosterDownloadProgressWidget`, la tabla legacy
  `HistoryTableWidget` y el dataclass `MediaItem` (−~460 líneas) ;
  unificado el patrón detach-on-close en `ui/worker_detach.py`
  (antes triplicado en ocio/settings/docker_logs; la unión además
  libera al instante si el hilo ya había terminado). Baseline mypy
  en `core`: 71 → 67 errores. Tests: 78 ficheros / 1.159 métodos (con S1+S2).
- **Auditoría 2026-12, estabilización pre-Fase 2:** `SyncWorker` ya
  no puede morir sin emitir señal (try envolvente en `run()`; antes
  un `OSError` de `load_safe()` dejaba la pestaña sin sync hasta
  reiniciar); drenaje de salida con deadline compartido (5 s,
  sync primero); la ficha de sesión ya no ejecuta el subprocess
  `opencode db path` en el hilo GUI (ruta convencional barata o
  sync asíncrono); la oferta de borrado tras migrar TMDB cubre
  *todas* las copias `*.pre-migration-*.bak` con Sí por defecto y
  también en fallo; `.gitignore` añade `*.corrupt-*`/`*.lock`;
  test de construcción de `PosterDownloadDialog` que destapó un bug
  real (`_set_only_missing` dependía del orden de señales entre
  radios: «forzar re-descarga» podía no aplicarse) — corregido para
  leer el estado real del radio; corregido un test vacuo de pausa
  de latencia (contaba la excepción, no las llamadas).
  Tests: 78 ficheros / 1.149 métodos (con la oleada 3).
- **Auditoría 2026-12, Fase 2 (oleada 1):** eliminados
  `GaugeCircle`/`CircularGauge` (muertos, sustituidos por `KpiCard`);
  roto el ciclo `player_widget <-> player_overlay/seek_slider`
  moviendo `format_time_ms` a `ui/player_time.py` (puro, importable
  en top-level; `player_widget` lo reimporta); extraídos a
  `ui/ocio_workers.py` los 4 workers QThread y el helper de
  desvinculado que vivían en `ocio_tab` (−242 líneas; `ocio_tab`
  re-exporta los nombres que los tests ya usaban); movido
  `core/net_latency.py` → `ui/latency_probe.py` (wrapper Qt puro,
  patrón `stats`/`stats_view`; la sonda sigue en `core.netstats`).
  Pendiente de oleadas siguientes: trocear el cuerpo de `OcioTab`,
  `PlayerWidget` y `SettingsDialog`, y el resto de wrappers Qt en
  `core/` (`monitor`, …).
- **Auditoría 2026-12, Fase 2 (oleada 2):** movido
  `core/drives_worker.py` → `ui/drives_worker.py` (wrapper Qt/QObject
  puro sobre `core.drives_info`); extraídos de `ocio_tab` a
  `ui/ocio_widgets.py` los widgets `LibraryGridWidget` e
  `HistoryTableWidget` (con re-export desde `ocio_tab`);
  extraídos a `ui/player_helpers.py` las constantes y helpers puros
  pre-clase de `player_widget` (rutas multimedia, drops, dispositivos
  de audio, constantes de guardado/resume; `player_widget` los
  reimporta y re-exporta, y `ocio_tab`/`settings_dialog` importan ya
  desde el módulo nuevo). `ocio_tab` 5.953 → 5.402 líneas en total;
  `player_widget` 5.425 → 5.126.
- **Auditoría 2026-12, Fase 1:** BLE001 activo en Ruff con ratchet por
  fichero (15 módulos de `core/` migrados — tipos estrechados o
  `noqa` justificado + logging en fallbacks silenciosos; la lista de
  ignores en `pyproject.toml` es la deuda pendiente y se reduce al
  limpiar cada fichero). Cobertura por ramas (`branch=true`):
  `fail_under` 50 → 55 (medido 58 % combinado) y mínimos por fichero
  en CI (`scripts/check_file_coverage.py`): ningún módulo de
  `core/`/`ui/` puede quedar sin cobertura (exento documentado:
  `singleinstance`, cubierto por la suite lenta). Los tests nuevos
  destaparon un bug real: el diálogo de logs de Docker no podía
  construirse (`addWidget` con un layout) y la excepción se tragaba
  en silencio — ver logs no hacía nada; corregido a `addLayout`.
  Tests: 78 ficheros / 1.150 métodos (con la estabilización).
- **Auditoría 2026-12, Fase 0:** la URL de releases prerelease se valida
  con la misma allowlist de GitHub que las estables (y se revalida en el
  diálogo antes de abrirla); `trailer_url` se normaliza a YouTube HTTPS
  (`core.tmdb_client.safe_trailer_url`) en TMDB, en la caché de
  Novedades y al abrirla desde la ficha; las imágenes de la ficha
  validan la URL inicial contra el CDN de TMDB; los diálogos de
  contraseña/clave (**M2**) vacían sus campos al cerrar y se destruyen;
  tras migrar la clave TMDB legacy se ofrece borrar la copia en claro;
  `.gitignore` cubre backups de bóveda, sesiones, cachés y logs rotados.
  El sync de sesiones de OpenCode corre en `SyncWorker` (QThread) en vez
  de bloquear el hilo GUI.
- **Seguridad (auditoría 2026-12, Fases 0–2):** redirects HTTP
  revalidados por salto en todos los clientes urllib (TMDB ya no puede
  filtrar el Bearer a otro host; imágenes solo `image.tmdb.org`),
  deadline total en las lecturas acotadas, `pkexec` de la regla udev
  solo con contenido verificado byte a byte, migración legacy con lock
  de proceso+hilo y copia sin sobrescritura atómica (`os.link`), parser
  de envelope de bóveda único (manager+backups; `iterations`
  obligatorio, sin defaults divergentes), `VaultManager.lock()` bajo
  el gate de persistencia, poda de backups solo sobre copias
  autenticadas por Fernet, validación estricta de IDs/clave TMDB y
  confinamiento de IDs de póster, `config` a prueba de JSON patológico
  y logs de Docker con salida acotada en memoria. `scripts/perf_bench.py`
  ya no puede tocar el perfil real en Windows (overrides forzados).
- **Calidad/CI:** gate Ruff bloqueante en CI (encontró nombres
  indefinidos latentes en la UI, ya corregidos), MyPy informativo con
  baseline documentado, cobertura con ratchet (`fail_under`) e informe
  XML como artefacto, `publish` exige la suite rápida de Windows,
  `concurrency` + `paths-ignore` de docs, `requirements-dev.txt`
  pineado, Dependabot con ignore de PySide6 ≥6.12, tests nuevos para
  `bin/devhub-task|notify` y el CLI temprano de `main.py`, y la suite
  slow genera su clip de prueba con ffmpeg en vez de exigir uno previo.
  Suite aislada de `QSettings` del equipo (la sección real guardada
  ensuciaba los tests de cierre de Ocio fuera de CI).

- **Ocio:** retirada la tarjeta de destacado (serie/película destacada) del
  Inicio; la vista abre directamente en las filas. Se eliminan el widget
  `_SpotlightHeader`, las señales `hero_*`, el cálculo `pick_hero`/
  `select_hero` de `core/row_model.py` y el QSS `ocioFeaturedCard`.
- **CI (Fase 1):** `persist-credentials: false` en los 6 checkout del
  workflow de release (el token ya no queda persistido en disco durante
  los jobs) y firma Ed25519 del AppImage **bloqueante** en `publish`:
  sin el secret del entorno release el job falla en vez de publicar un
  borrador sin `.sig` que el updater rechazaría siempre. Docs
  actualizadas a la 0.4.0 (antes decían 0.1.0) y conteos de tests
  corregidos (71 ficheros / ~1.029 métodos).
- **Red (Fase 2a):** `read_body_bounded` lee por trozos de 64 KiB con
  tope total `limit + 1` (un flujo infinito se corta sin acumular más
  en memoria) y lo usan también weather, update-check y la descarga
  de imágenes (antes duplicaban el patrón con fallback `read()` sin
  límite); corregido el off-by-one que dejaba pasar 10 MiB + 1 byte.
- **Red (Fase 2b):** la clave TMDB viaja solo en el header
  `Authorization: Bearer` (fuera de la URL: ya no puede aparecer en
  logs ni en mensajes de error, que dejan de interpolar la excepción);
  el updater revalida su allowlist HTTPS/GitHub en **cada** salto de
  redirect (antes solo la URL inicial) en `fetch_text` y
  `download_asset`; y las descargas de imágenes exigen HTTPS hacia
  `image.tmdb.org` en `tmdb_client.download_image` y en poster_downloader.
- **Bóveda (Fase 3):** el rehash oportunista de `unlock()` ahora corre
  bajo el mismo `_locked()` + recarga del sobre que el CRUD: una
  mutación concurrente ya no puede perderse en silencio al quedar
  revertida por el snapshot previo al refuerzo KDF (espera al lock y
  falla explícitamente si su sesión no puede leer los parámetros
  nuevos). Best-effort intacto: si el guardado falla, se restaura el
  estado previo y la bóveda sigue desbloqueada con el KDF antiguo.
- **Migración (Fase 4):** nuevo helper canónico `core/atomic_write.py`
  (temporal `O_EXCL` en el mismo dir + fsync + `0600` verificado en el
  descriptor + `os.replace` con reintentos + fsync de directorio) y la
  migración legacy lo adopta: copia atómica por streaming con SHA256
  (una interrupción ya no deja un destino truncado que bloquee la
  siguiente pasada como falso conflicto), directorios `0700`, árbol
  de pósters vía temporal + `os.replace`, informe escrito atómicamente
  y fallo de migración visible en el log desde `ensure_directories`
  (antes: excepción tragada en silencio).
- **Bóveda rediseñada:** tema scoped propio (`VAULT_QSS`), página
  desbloqueada con pill de estado, fila compacta de copias, tabla
  con acciones por fila (mostrar/ocultar y copiar), edición de
  credenciales (botón, Enter/F2, doble clic y menú contextual),
  borrado con Supr, auto-ocultado del revelado y caducidad del
  portapapeles. La gestión de la clave TMDB sale de esta pestaña y
  pasa a **Ajustes → Biblioteca → Clave TMDB** (sigue cifrada en la
  bóveda; la migración de claves antiguas se ofrece desde ahí).
- **LED del ratón G203 en pantalla completa (corregido):** el
  protocolo HID directo enviado hasta ahora era ignorado por el
  firmware Lightsync (`c092`/`c09d`) y el LED nunca se apagaba en
  el reproductor (la escritura parecía tener éxito en silencio).
  Ahora se usa la secuencia upstream verificada en hardware:
  prólogo «desactivar memoria onboard» (`10ff0e5b010305`),
  apagado como sólido negro (este protocolo no tiene modo
  «off») y restauración con ciclo `0x1B`, con una pausa de 0,3 s
  tras el prólogo sin la cual la restauración se ignora. Además:
  la caché negativa de HID expira a los 30 s (la regla udev
  instalada en la primera sesión surte efecto sin salir de
  pantalla completa), el intento de instalarla se rearme entre
  sesiones de cine, el vigía de FS reintenta también en pausa y
  un fallo de apagado deja un único aviso en el log.

## [0.4.0] — 2026-12-18

- **Seguridad (bóveda):** KDF elevado a PBKDF2-HMAC-SHA256 con 600 000
  iteraciones; las bóvedas antiguas se refuerzan automáticamente al
  desbloquear (rehash), sin quedarse ancladas en parámetros viejos.
- **Seguridad (actualización):** la auto-actualización en Linux exige
  firma Ed25519 válida (clave pública fijada en el cliente,
  *fail-closed*: sin `.sig` no se instala nada), con descarga acotada
  en bytes/tiempo y verificación+instalación fuera del hilo GUI. Las
  releases se firman en CI (`<AppImage>.sig` junto al AppImage).
- **Dashboard:** fila KPI a ancho completo con minigráfica de
  tendencia (CPU/RAM/GPU) o barra (disco) y niveles semánticos
  ok/aviso/crítico; procesos en tabla segmentada CPU/RAM/GPU; red con
  doble serie bajada/subida y pico etiquetado; Docker con acción
  principal etiquetada («Parar»/«Iniciar»).
- **Estabilidad:** el shutdown ya no pierde hilos de fetch vivos;
  cerrar Ajustes o los logs de Docker no destruye QThreads en marcha;
  el inhibidor de suspensión cosecha al hijo tras el kill (sin
  zombies); topes de lectura HTTP y errores de sesión/Docker ya no
  silenciosos; diálogos modales efímeros con `WA_DeleteOnClose`;
  re-descarga de pósters en QThread (fuera del hilo GUI); QImage en
  workers y QPixmap solo en el hilo GUI.
- **Reproductor:** un solo toggle por clic en el vídeo y pantalla
  completa en su propio monitor; inhibición de bloqueo persistente
  vía QDBus en fullscreen.
- **CI/packaging:** permisos mínimos por job, actions fijadas por SHA
  y herramientas con versión exacta; cobertura informativa en el gate
  rápido de Linux; tope `PySide6<6.12` (la 6.12.x pierde una
  referencia de True por emisión Qt→Python y aborta en CPython 3.10);
  guarda automática de que la receta del AppImage (nombre de fichero
  y `app_info.version`) coincide con `core/version.py`.
- **Limpieza:** eliminado `core/tasks_watcher.py` (código muerto, no
  instanciado) y módulos UI sin referencias; ramas de desarrollo ya
  mergeadas eliminadas.

## [0.3.1] — 2026-12-18

- **Dashboard (rediseño UI/UX completo, solo presentación):** fila KPI a
  ancho completo con minigráfica de tendencia (CPU/RAM/GPU) o barra
  (disco) y niveles semánticos ok/aviso/crítico en sustitución de los
  anillos de colores por métrica; procesos en una tabla segmentada
  CPU/RAM/GPU con barra de nivel relativo; red con doble serie
  bajada/subida y pico etiquetado; Meteorología y Auriculares
  compactos en fila inferior (mañana se resume en la línea de estado
  meteorológico); Docker con acción principal etiquetada («Parar» /
  «Iniciar») y menú «Más»; unidades con uso en una línea y umbral de
  color. Botón «Pausar» para inspeccionar valores, lenguaje único de
  frescura («· en vivo»), stretch responsive del cuerpo y texto
  accesible en las KPI. Sin cambios de datos: mismos hilos, cachés y
  señales. Captura del README regenerada a 1280×820.
- **Tests (poda Fase 0):** la suite pasa de 109 a 64 ficheros
  (1.640 → ~950 tests) eliminando tests de desarrollo/visual y de UI
  duplicados por fases; se rescata la lógica pura que había dentro de
  los ficheros eliminados (`sanitize_ui_settings`, `storage_info`,
  helpers de audio y formato de título FS). Sin cambios de producto.
- **Windows (build):** por fin se genera el instalador `DevHub-Setup`
  en CI. El frozen se colgaba al validar (`--version` importaba toda
  la GUI antes de responder) y el script de Inno usaba una página de
  desinstalación inexistente; ahora el CLI sale sin cargar Qt, la
  validación está acotada con timeout y el borrado de datos al
  desinstalar se pregunta con confirmación (No por defecto). El
  instalador Windows sigue siendo **experimental**, sin validar aún
  en una máquina Windows real (ver `docs/VALIDACION-WINDOWS.md`).

## [0.3.0] — 2026-12-17

- **Reproductor (Fase 1: correcciones y resiliencia):** soltar el slider
  de volumen ya no emite un seek espurio y el clic-seek ya no hace doble
  `setPosition`; atajos de teclado en modo embebido (Espacio, ←/→ ±20 s,
  ↑/↓ volumen, M, F) con guardas de visibilidad/foco, foco real en
  pantalla completa y teclas FS alineadas a ±20 s; mensajes de estado
  (buffering, reanudación, fin, error) visibles también en pantalla
  completa. Las sesiones de visionado ganan heartbeat de 30 s y
  checkpoint al cambiar de pestaña/minimizar (un crash ya no pierde
  todo lo visto), el JSONL repara líneas parciales, usa lock de fichero
  y `fsync` de directorio, y el cierre por error ya no deja sesiones
  huérfanas. «Detener» persiste la marca de reinicio en el historial
  (sobrevive al reinicio de la app), un resume abandonado ya no se
  sobrescribe con ~0, `_ended` se resetea al buscar atrás/reproducir,
  el historial se poda a 5.000 entradas y al abrir solo se lee una vez.
  El hijo `systemd-inhibit` muere con DevHub (`PR_SET_PDEATHSIG`) y el
  inhibidor gana lock de hilo. Tests nuevos en
  `tests/test_player_phase1.py`.
- **Reproductor (modo cine):** en pantalla completa reproduciendo o en
  pausa, el monitor del Panel se pausa por completo (sin recolectar,
  emitir ni repintar) y la sonda de latencia se suspende; al salir se
  reanuda todo. Los watchdogs de inhibición de bloqueo y del LED del
  ratón reintentan con backoff de 30 s tras un fallo (antes cada
  200 ms: spawns/scanos hidraw bloqueantes en el hilo GUI tumbaban
  frames — vídeo a tirones con audio perfecto), el escaneo HID del
  G203 se cachea hasta salir de FS, y el guardado periódico de
  progreso ya no reconstruye el historial mientras se reproduce.
  Corrección sobre el hallazgo: `TasksWatcher` no se instancia en la
  app (código muerto) y la pestaña Actividad no tiene timer periódico.
- **Ajustes globales:** el botón ⚙ de la barra de título está siempre
  disponible en todas las secciones (además de `Ctrl+,` y la bandeja) y
  se eliminó el botón duplicado dentro de Ocio. El diálogo se reorganiza
  en 8 pestañas: Biblioteca · Reproducción · General · Apariencia ·
  Bóveda · Panel (Meteorología + Red) · Mantenimiento · Actualizaciones.
- **Nuevas opciones:** salida de audio del reproductor y descarga de
  portadas; duración de notificaciones y respeto de su interruptor;
  copias automáticas de la bóveda (activar y nº de copias); comprobación
  automática de actualizaciones (intervalo, comprobar ahora, olvidar
  versión omitida); opciones avanzadas de intervalos y límite de tareas.
- **Ocio:** el reproductor apaga el LED del Logitech G203 en
  pantalla completa (reproduciendo o en pausa) y lo restaura al
  salir, cerrar o fallar la reproducción. Cero dependencias para el
  usuario: HID directo con la stdlib (Linux vía `hidraw`, Windows
  10/11 vía SetupAPI/ctypes, sin drivers ni servicios). En Linux la
  propia app instala su regla udev (pkexec, una sola vez; viaja en
  el AppImage en `assets/udev/`); `ratbagctl`/OpenRGB solo se usan
  como respaldo silencioso si ya están instalados. Kill-switch
  `DEVHUB_NO_MOUSE_LED=1`.
- **Icono y barra del reproductor:** icono de la app nuevo (terminal
  reinventado, SVG de trazos sin texto; PNGs 16–256 e ICO regenerados,
  `.DirIcon` PNG en el AppImage, `setWindowIcon` y bandeja
  multipixmap). La barra de controles es ahora una sola
  (`ControlOverlay` reutilizada en ventana normal y fullscreen):
  volumen con mínimo garantizado de 90px, botón «siguiente episodio»
  en esmeralda y salida de audio con icono de auriculares.

## [0.2.0] — auto-update 1-clic (Linux)

- **Linux AppImage:** botón *Actualizar ahora* en el diálogo de versión:
  descarga con progreso a `~/.local/share/devhub/updates/`, verifica
  SHA256 contra el publicado en la Release, sustituye el AppImage
  (conserva `.bak` del anterior) y ofrece reiniciar.
- Sin SHA256 publicado o sin permiso de escritura no se instala nada
  (se explica el motivo); Windows mantiene el flujo manual.
- `docs/ACTUALIZAR.md` actualizado con el nuevo flujo.

## [0.1.0] — vista previa (preview)

Primera publicación:

- AppImage x86_64 basado en Ubuntu 22.04 (glibc 2.35).
- Instalador Windows 10/11 x64 (experimental, empaquetado onedir).

### Añadido

- Monitor del sistema (CPU/RAM/GPU), top de procesos, Docker básico
  (iniciar/parar/reiniciar + logs con confirmación), discos, red local
  + latencia TCP opt-in y meteorología Open-Meteo opt-in.
- Bóveda cifrada (Fernet + PBKDF2-HMAC-SHA256, 390 000 iteraciones),
  bloqueo automático por inactividad, copias verificadas y ACL privada.
- Ocio: biblioteca local de películas y series, reproductor integrado
  (QtMultimedia + FFmpeg del bundle), tarjeta del siguiente capítulo
  con autoplay cancelable, estadísticas locales de visionado.
- Pósters TMDB opt-in (clave cifrada en la bóveda), comprobación de
  versiones contra GitHub Releases (solo aviso, sin descargas).
- Empaquetado Linux AppImage + instalador Windows experimental y
  documentos de instalación, actualización, desinstalación y construcción.

### Estado

- **Windows:** empaquetado e instalador publicados como **experimental**,
  pero **no validados en Windows real**; la compatibilidad no está
  garantizada (ver `docs/VALIDACION-WINDOWS.md`).
- **Wayland:** no validado en sesión real; la app elige el plugin Qt
  según la sesión.

[0.6.1]: https://github.com/RubenMeju/devhub/releases/tag/v0.6.1
[0.6.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.6.0
[0.5.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.5.0
[0.4.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.4.0
[0.3.1]: https://github.com/RubenMeju/devhub/releases/tag/v0.3.1
[0.3.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.3.0
[0.2.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.2.0
[0.1.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.1.0
