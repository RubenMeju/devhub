# devhub — Developer Hub

Centro personal para desarrolladores en escritorio: monitor del sistema,
gestor de tareas, bóveda cifrada de contraseñas y centro multimedia (Ocio).
Hecho con Python + PySide6.

## Sobre DevHub

DevHub es un proyecto personal que he creado para mi propio uso, con el objetivo de reunir en una sola aplicación herramientas de monitorización del sistema, gestión de tareas, almacenamiento seguro de información y organización multimedia.

Aunque inicialmente está desarrollado para cubrir mis propias necesidades, he decidido compartirlo públicamente por si puede resultar útil a otras personas.

Si quieres utilizar DevHub, modificarlo, adaptarlo a tus necesidades o contribuir a mejorarlo, eres libre de hacerlo dentro de los términos de su licencia.

Cualquier aportación, sugerencia, corrección de errores o mejora será bienvenida.

DevHub es un proyecto personal abierto a la colaboración de quien quiera formar parte de su evolución.

## Características

- **Dashboard**: métricas en vivo de CPU / RAM / GPU, top de procesos y contenedores Docker (si está disponible).
- **Actividad**: experiencia OpenCode (sesiones, tareas `todo` por sesión, uso de suscripción Go). Privacidad: solo metadatos y agregados; nunca prompts, transcripciones, argumentos ni diffs. La CLI `bin/devhub-task` sigue disponible para tareas manuales.
- **Bóveda**: gestor local de contraseñas cifrado con Fernet (PBKDF2-HMAC-SHA256, 390 000 iteraciones). La contraseña maestra nunca se guarda en disco; el archivo `vault.enc` se escribe de forma atómica y con permisos privados (`0600` en Linux, ACL solo-usuario en Windows).
- **Ocio**: biblioteca visual de películas/series locales con escaneo en segundo plano, pósters, búsqueda, historial de reproducidos, reproductor integrado (QtMultimedia + FFmpeg empaquetado) y descarga opcional de pósters desde TMDB.
- Ventana sin bordes con title-bar propia, tema oscuro y bandeja del sistema.

## Sistemas operativos

- **Linux**: entorno principal de desarrollo y pruebas. Primera release
  probada en **Ubuntu 24.04 (x86_64, X11)**. La base del AppImage es
  Ubuntu 22.04 (glibc 2.35) para compatibilidad con Mint 21.x/22.x y
  Ubuntu 22.04+, pendientes de validación en máquina real (ver matriz
  en el informe de release).
- **Windows 10 / 11**: empaquetado y adaptación preliminar implementados, pero **no probados ni validados en Windows real. La compatibilidad no está garantizada.** Las recetas (`packaging/windows/`) y las rutas están implementadas en el código, pero pendientes de validación: si lo pruebas, agradeceré que reportes el resultado. Ver [`docs/VALIDACION-WINDOWS.md`](docs/VALIDACION-WINDOWS.md).

No se promete compatibilidad con macOS ni con otras arquitecturas distintas de `x86_64`.

## Requisitos

- Python 3.10+ (desarrollo actual con Python 3.12).
- Dependencias Python fijadas en `requirements.txt` para distribución (`PySide6_Essentials==6.11.3`, `PySide6_Addons==6.11.3`, `shiboken6==6.11.3`, `psutil==7.2.2`, `cryptography==50.0.2`, `cffi==2.1.1`, `pycparser==3.11`; ver `docs/BUILDING.md` §1 y `docs/DEPENDENCY-MANIFEST.md`). `pyproject.toml` declara solo pisos mínimos.
- En Linux, bibliotecas del sistema para Qt6 (habitualmente ya presentes en Mint/Ubuntu: `libgl1`, `libegl1`, `libxkbcommon0`, `libdbus-1-3`, `libfontconfig1`).
- Opcional: `docker` (pestaña Docker), reproductor de vídeo externo para abrir medios, `notify-send` (notificaciones en Linux).

## Instalación en Linux

### Opción A — AppImage (recomendado para usar, cuando haya Release)

1. Descarga `DevHub-<versión>-x86_64.AppImage` desde GitHub Releases.
2. Hazlo ejecutable: `chmod +x DevHub-*.AppImage`.
3. Ejecútalo desde cualquier carpeta. No necesita instalación.
4. Opcional: activa *Iniciar con el sistema* desde la bandeja (crea `~/.config/autostart/devhub.desktop`).

### Opción B — desde código fuente

```bash
git clone https://github.com/RubenMeju/devhub.git
cd devhub

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py
```

Ver detalles en [`docs/INSTALAR.md`](docs/INSTALAR.md).

## Instalación en Windows

> **Windows 10/11: empaquetado y adaptación preliminar implementados, pero no probados ni validados en Windows real. La compatibilidad no está garantizada.** Las recetas son preliminares: no se afirma que el instalador funcione, ni que la bandeja, el autostart, la instancia única o las ACL NTFS funcionen.

1. Construye en Windows con PyInstaller instalado:
   `pyinstaller packaging/windows/devhub.spec` → `dist/devhub/devhub.exe` (+ `devhub-task.exe`).
2. Genera el instalador con Inno Setup 6:
   `iscc packaging\windows\installer.iss` → `dist-installer\DevHub-Setup-<versión>.exe`.
3. El instalador funciona por usuario (no pide administrador) e incluye inicio automático opcional (`HKCU\...\Run`) y acceso directo opcional.

Cuando haya una Release pública, bastará con descargar `DevHub-Setup-<versión>.exe` y seguir el asistente. Ver [`docs/INSTALAR.md`](docs/INSTALAR.md).

## Dónde viven tus datos

DevHub separa estrictamente **programa** y **datos personales**. Los instaladores solo escriben el programa; tus datos sobreviven a actualizaciones y desinstalaciones.

| Sistema | Configuración | Datos (bóveda, tareas, historial, pósters) |
|---|---|---|
| Linux | `~/.config/devhub/` | `~/.local/share/devhub/` |
| Windows 10/11 | `%APPDATA%\DevHub` | `%LOCALAPPDATA%\DevHub` |

Ficheros: `config.json`, `vault.enc` (bóveda cifrada), `tasks.json`,
`media_history.json`, `media_tmdb_cache.json`, `media_posters/`,
`migration_backup/`, `migration_report*.json`, `vault_backups/` (copias
automáticas verificadas de la bóveda).

Nunca copies tu `vault.enc` ni tu `config.json` al repositorio. Están cubiertos por `.gitignore`.

## Bóveda y seguridad

- La contraseña maestra **nunca se guarda en disco**; solo se deriva una clave Fernet con PBKDF2-HMAC-SHA256 (390 000 iteraciones) y sal aleatoria de 16 bytes.
- `vault.enc` contiene un sobre JSON con parámetros KDF + token cifrado. Se escribe de forma atómica y con permisos privados.
- Permisos: directorios `0700`, ficheros `0600` en Linux; ACL NTFS solo-usuario en Windows (con advertencia visible si no puede aplicarse).
- La migración de rutas antiguas (`core/migration.py`) solo copia, nunca mueve ni sobrescribe: ante dos `vault.enc` distintas se detiene y pide tu decisión.
- Buenas prácticas: mantén permisos `0600/0700` en tus carpetas de datos, no compartas tu `vault.enc`, y haz copia de seguridad de tus datos antes de actualizar (la bóveda sin contraseña maestra es irrecuperable por diseño).

## Configuración de TMDB

Los pósters se descargan de [TMDB](https://www.themoviedb.org/) solo si tú lo activas:

1. Consigue una API key gratuita en [TMDB API settings](https://www.themoviedb.org/settings/api).
2. En DevHub ve a **Ocio → ajustes**, pega la key y activa la descarga.
3. La key se guarda cifrada dentro de tu bóveda (`vault.enc`, sección privada `app_data.tmdb.api_key`) y solo se envía a `api.themoviedb.org`. Nunca se incluye en el repositorio ni se guarda en `config.json` (las versiones antiguas que la guardaban en `config.json` se migran automáticamente).

Atribución: este producto utiliza la API de TMDB pero no está respaldado ni certificado por TMDB. Los pósters y metadatos pertenecen a sus respectivos propietarios.

## Actualización y desinstalación

- **Comprobación de versiones (solo aviso):** DevHub puede consultar informativamente el último Release estable en GitHub (`core/update_check.py` + `core/update_worker.py`) y mostrarte un diálogo con la novedad, la fecha, las notas y botones para descargar manualmente o ver la Release. **No descarga, no ejecuta ni instala nada por sí mismo.** Incluye caché de comprobación, omisión de versiones y comprobación manual (bandeja → *Buscar actualizaciones…*, o desde *Acerca de*). Ver [`docs/ACTUALIZAR.md`](docs/ACTUALIZAR.md).
- **No existe actualizador automático.** Cualquier promesa de "actualización con un clic" correspondería a trabajo futuro con verificación de firma y hash, aún no implementado.
- **Desinstalación:** conserva tus datos por defecto en ambos sistemas. Bórralos a mano solo si quieres eliminarlos definitivamente. Ver [`docs/DESINSTALAR.md`](docs/DESINSTALAR.md).

## Estructura del proyecto

```
devhub/
├── main.py              # entry point Qt (QApplication + MainWindow)
├── core/
│   ├── config.py config_lock.py  # rutas XDG/APPDATA + load/save config + lock
│   ├── monitor.py       # hilo de monitor CPU/RAM/GPU/Docker
│   ├── task_manager.py tasks_watcher.py  # modelo de tareas manuales (headless)
│   ├── vault_manager.py vault_backup.py  # bóveda Fernet + PBKDF2 + backups
│   ├── media_manager.py # escaneo y agrupado de pelis/series + historial + caché TMDB
│   ├── tmdb_client.py tmdb_provider.py tmdb_key_store.py  # TMDB (clave en bóveda)
│   ├── tmdb_legacy_migration.py tmdb_worker_registry.py
│   ├── poster_downloader.py
│   ├── opencode_source.py opencode_cache.py opencode_usage.py  # Actividad (solo metadatos)
│   ├── notifications.py
│   ├── platform_utils.py # rutas/terminal/shell por SO
│   ├── autostart.py singleinstance.py filelock.py
│   ├── migration.py update_check.py version.py
│   ├── history_progress.py
├── ui/                  # MainWindow, Actividad (opencode_tab), Bóveda, Ocio,
│                        # Dashboard, diálogos, tray, theme (+ tasks_components)
├── bin/
│   ├── devhub-task      # CLI de tareas
│   └── devhub-notify    # helper de notificaciones
├── packaging/
│   ├── linux/           # AppImageBuilder.yml, AppRun.sh, launcher, .desktop
│   └── windows/         # devhub.spec (PyInstaller), installer.iss (Inno Setup)
├── docs/                # INSTALAR / ACTUALIZAR / DESINSTALAR / BUILDING /
│                       # VALIDACION-WINDOWS / DEPENDENCY-MANIFEST
├── assets/              # iconos propios (SVG/PNG/ICO)
├── tests/
├── requirements.txt pyproject.toml
└── LICENSE
```

## Tests

```bash
source venv/bin/activate
python -m pytest -q
# o
python -m unittest discover -s tests -v
```

Sin `venv` activo también puedes validar sintaxis con `python3 -m py_compile`.

## Cómo contribuir

1. Haz un fork y crea una rama descriptiva.
2. Describe el problema o la mejora en el issue/PR.
3. Añade o actualiza tests cuando sea posible (`tests/`).
4. No incluyas datos personales, bóvedas, API keys ni binarios generados (`dist/`, `*.AppImage`, `venv/`).
5. Comprueba `python -m pytest -q` antes de proponer cambios.

Toda aportación (código, documentación, pruebas en Windows, traducciones, reporte de errores) es bienvenida dentro de los términos de la licencia MIT.

## Licencia

MIT — ver [`LICENSE`](LICENSE).

Copyright (c) 2026 RubenMeju.

Dependencias con sus propias licencias: PySide6/Qt (LGPL-3.0-only o GPL, a elegir; el uso por enlace dinámico/wheels exige conservar avisos LGPL en la distribución binaria), `psutil` (BSD-3-Clause), `cryptography` (Apache-2.0 o BSD-3-Clause). Los iconos de `assets/` son propios del proyecto. Los pósters/metadatos de TMDB pertenecen a sus propietarios (ver sección TMDB).
