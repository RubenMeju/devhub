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
2. Hazlo ejecutable: clic derecho → Propiedades → *Permitir ejecutar*,
   o en terminal: `chmod +x DevHub-*.AppImage`.
3. Ejecuta el AppImage desde cualquier carpeta (no lo muevas a rutas
   temporales si quieres usar inicio automático).
4. Opcional: al primer arranque la app puede crear
   `~/.config/autostart/devhub.desktop` si activas *Iniciar con el sistema*
   desde la bandeja.

Sin AppImage (desarrollo): `python3 -m venv venv && venv/bin/pip install -r
requirements.txt && venv/bin/python main.py`.

Dependencias del sistema para Qt6: `libgl1 libegl1 libxkbcommon0
libdbus-1-3 libfontconfig1` (normalmente ya presentes en Mint).

## Windows 10/11 — instalador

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
