# Instalar DevHub

## Dónde viven tus datos (importante)

DevHub separa **programa** y **datos personales**. Los instaladores solo
escriben el programa; tus datos nunca están dentro de la carpeta de
instalación y sobreviven a actualizaciones y desinstalaciones.

| Sistema | Configuración | Datos (bóveda, tareas, historial, pósters) |
|---|---|---|
| Linux Mint | `~/.config/devhub/` | `~/.local/share/devhub/` |
| Windows 10/11 | `%APPDATA%\DevHub` | `%LOCALAPPDATA%\DevHub` |

Ficheros: `config.json`, `vault.enc` (bóveda cifrada Fernet), `tasks.json`,
`media_history.json`, `media_tmdb_cache.json`, `media_posters/`,
`migration_backup/`, `migration_report*.json`.

## Linux Mint — AppImage (recomendado)

1. Descarga `DevHub-<versión>-x86_64.AppImage` desde GitHub Releases
   (repositorio `RubenMeju/devhub`).
2. (Opcional pero recomendado) verifica la integridad con el SHA256
   publicado junto a la Release (`SHA256.txt` o asset `.sha256`):
   `sha256sum DevHub-*.AppImage` y compara.
3. Hazlo ejecutable: clic derecho → Propiedades → *Permitir ejecutar*,
   o en terminal: `chmod +x DevHub-*.AppImage`.
4. Ejecuta el AppImage desde cualquier carpeta (no lo muevas a rutas
   temporales si quieres usar inicio automático).

> **Si no arranca (Ubuntu 22.04+/24.04, Mint 21/22):** las distribuciones
> recientes ya no traen `libfuse2`, que el runtime AppImage necesita para
> montarse. Instálalo (`sudo apt install libfuse2`) o usa el modo sin
> FUSE: `DevHub-*.AppImage --appimage-extract-and-run` (más lento al
> arrancar, misma app).
5. Opcional: al primer arranque la app puede crear
   `~/.config/autostart/devhub.desktop` si activas *Iniciar con el sistema*
   desde la bandeja.

Sin AppImage (desarrollo): `python3 -m venv venv && venv/bin/pip install -r
requirements.txt && venv/bin/python main.py`.

Dependencias del sistema para Qt6: `libgl1 libegl1 libxkbcommon0
libdbus-1-3 libfontconfig1` (normalmente ya presentes en Mint).
Para el reproductor integrado con sonido: PulseAudio/PipeWire o ALSA
del sistema (`libpulse0`, `libasound2` viajan como dependencia apt del
propio AppImage; el servidor de sonido lo pone tu distribución).

## Reproductor integrado (formatos probados)

El AppImage incluye QtMultimedia con FFmpeg empaquetado (LGPL): no
necesitas instalar nada más. Probado en 0.1.0:

- Contenedor MP4 (H.264 + AAC): vídeo y audio.
- WebM (VP9, sin pista de audio en la prueba): vídeo.
- MP3: audio.
- Archivo corrupto: error controlado en la interfaz, sin caídas.

Si un formato no abre, DevHub lo indica y conserva la opción de abrirlo
con tu reproductor externo habitual (vía `xdg-open`).

## Windows 10/11 — instalador (experimental)

> **Aviso:** el instalador se publica como experimental. No ha sido
> probado ni validado en Windows real; la compatibilidad no está
> garantizada. Ver `docs/VALIDACION-WINDOWS.md`.

1. Descarga `DevHub-Setup-<versión>.exe` desde GitHub Releases.
2. Ejecútalo (no pide administrador: instala solo para tu usuario en
   `C:\Program Files\DevHub` o tu carpeta de programas de usuario).
3. El asistente ofrece: acceso directo de escritorio (opcional) e
   *Iniciar DevHub con Windows* (opcional, clave `HKCU\...\Run`).
4. `devhub-task.exe` queda junto al programa para automatizaciones.

Requisitos: Windows 10 1809+ / 11, Docker Desktop opcional (solo pestaña
Docker), driver NVIDIA opcional (métricas GPU).

## Primera ejecución

- El icono de la **bandeja** indica que DevHub sigue activo al cerrar la
  ventana (ver `docs/ACTUALIZAR.md` y ajustes de bandeja).
- Crea tu **contraseña maestra** de la bóveda (mínimo 8 caracteres).
  No se guarda en disco: si la olvidas, el contenido cifrado es irrecuperable.
- En *Ocio → ajustes* puedes pegar tu API key de TMDB para pósters
  (se guarda cifrada en tu bóveda `vault.enc`, nunca sale salvo a api.themoviedb.org).
