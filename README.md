<div align="center">
<img src="assets/devhub.svg" alt="DevHub" width="110" />

# 🧰 DevHub

**Todo tu escritorio en una ventana — y nada sale de tu máquina.**

Dashboard en vivo · Actividad de OpenCode · Bóveda cifrada · Centro multimedia

<br>

[![Última versión](https://img.shields.io/github/v/release/RubenMeju/devhub?label=%C3%BAltima%20versi%C3%B3n&color=brightgreen)](https://github.com/RubenMeju/devhub/releases/latest)
[![Licencia](https://img.shields.io/github/license/RubenMeju/devhub)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)

<br>

[**⬇️ Descargar última versión**](https://github.com/RubenMeju/devhub/releases/latest) · [**▶️ Ver la demo**](#demo) · [**⭐ Dar una estrella**](https://github.com/RubenMeju/devhub)

<br>

[**Características**](#caracteristicas) ·
[**Instalación**](#instalacion) ·
[**Seguridad**](#seguridad) ·
[**Contribuir**](#contribuir)

</div>

<a id="demo"></a>

## ▶️ Demo

<div align="center">
<img src="docs/screenshots/demo.gif" alt="Demo animada de DevHub: Dashboard con métricas en vivo, biblioteca de Ocio, Actividad de OpenCode y bóveda bloqueada" width="80%" />
</div>

| 🔒 **Local y privado** | 🪶 **Sin cuenta ni suscripciones** | 💚 **Abierto y en español** |
|---|---|---|
| Tus datos no salen de tu equipo: sin telemetría, sin nube obligatoria. | Una sola ventana para sistema, tareas, contraseñas y cine en casa. | Código abierto (MIT), hecho con Python + PySide6. |

DevHub nació como un proyecto personal para reunir en **una sola aplicación** lo que uso cada día: monitorización del sistema, gestión de tareas, almacenamiento seguro de información y organización multimedia.

Lo comparto públicamente por si le resulta útil a alguien más. Eres libre de **usarlo, modificarlo, adaptarlo o mejorarlo** dentro de los términos de su licencia, y cualquier aportación, sugerencia o corrección de errores es bienvenida. 💚

---

<a id="caracteristicas"></a>

## ✨ Características

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/screenshots/dashboard.png" alt="Dashboard de DevHub en vivo" width="100%" />

### 📊 Dashboard
- **Todo tu sistema de un vistazo**, en vivo: CPU (con uso por núcleo), RAM y swap, GPU, disco con E/S, red con IP local y procesos ordenables por consumo (CPU/RAM), con Administrador de procesos completo para buscar y terminar o forzar el cierre de un proceso. El muestreo se pausa solo cuando el Dashboard no está visible (salvo con el Administrador abierto).
- **Docker sin salir de la app**: iniciar, parar, reiniciar y ver logs.
- Discos, red local (latencia TCP solo si la activas) y **meteorología** Open-Meteo.

</td>
<td width="50%" valign="top">
<img src="docs/screenshots/actividad.png" alt="Actividad de OpenCode: consumo de suscripción y sesiones" width="100%" />

### ✅ Actividad
- Tus sesiones **OpenCode** y tareas `todo` por sesión, y el **consumo de tu suscripción Go** (mes, semana y ventana de 5 horas).
- 🔒 Solo metadatos y agregados: **nunca** prompts, transcripciones, argumentos ni diffs.
- CLI `bin/devhub-task` para añadir tareas a mano.

</td>
</tr>
<tr>
<td width="50%" valign="top">
<img src="docs/screenshots/boveda.png" alt="Bóveda bloqueada de DevHub" width="100%" />

### 🔐 Bóveda
- Tu gestor de contraseñas **100 % local**, cifrado con **Fernet** (PBKDF2-HMAC-SHA256, 600 000 iteraciones; las bóvedas antiguas se refuerzan solas al desbloquear).
- La contraseña maestra **nunca se guarda en disco**.
- `vault.enc` se escribe de forma atómica y con permisos privados.

</td>
<td width="50%" valign="top">
<img src="docs/screenshots/ocio.png" alt="Ocio: biblioteca local con filas de películas y series" width="100%" />

### 🎬 Ocio
- Tu biblioteca de películas, series y música, con **pósters** y búsqueda (escaneo en segundo plano).
- Continuar viendo, historial y **Novedades** (estrenos TMDB, opcional).
- **Reproductor integrado** (QtMultimedia + FFmpeg) con tarjeta del siguiente capítulo y autoplay cancelable (8 s, desactivable en Ajustes → Reproducción). Volumen hasta 200 % en Linux/PipeWire (ganancia por stream; Qt topa al 100 % en el resto de plataformas).
- **Controles de audio y vídeo completos:** indicador «NN %» al mover el volumen, menú de audio (pista + dispositivo de salida), capítulos con marcas en la barra de progreso (vía ffprobe, si está), siguiente vídeo de la carpeta, temporizador de apagado, aviso de reanudación con «empezar desde el principio» y diagnóstico copiable en Ajustes → Reproducción. Los archivos abiertos con «Abrir con DevHub» aparecen en «Continuar viendo» y pueden moverse desde el reproductor a la carpeta de películas.
- **Estadísticas** locales de visionado: horas, rachas y semana.

</td>
</tr>
</table>

🪟 Además: ventana sin bordes con title-bar propia, **tema oscuro**, **bandeja del sistema** y atajos de teclado (F1).

<sub>Capturas y demo con datos de demostración en un perfil temporal (sin datos personales), generadas con <code>scripts/capture_screenshots.py</code>.</sub>

---

<a id="instalacion"></a>

## 🚀 Instalación

### 🐧 Linux — AppImage *(recomendada)*

```bash
# 1. Descarga DevHub-<versión>-x86_64.AppImage desde GitHub Releases
# 2. Hazlo ejecutable
chmod +x DevHub-*.AppImage
# 3. Ejecútalo desde cualquier carpeta (no requiere instalación)
./DevHub-*.AppImage
```

💡 Opcional: activa *Iniciar con el sistema* desde la bandeja (crea `~/.config/autostart/devhub.desktop`).

**En 30 segundos desde el código** (requiere Python 3.12+):

```bash
git clone https://github.com/RubenMeju/devhub.git
cd devhub
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python main.py
```

📖 Todos los detalles (incl. el problema de `libfuse2` en distros recientes) en [`docs/INSTALAR.md`](docs/INSTALAR.md).

### 🪟 Windows

> [!WARNING]
> **Instalador experimental, no probado en Windows real: la compatibilidad no está garantizada.** La Release incluye `DevHub-Setup-<versión>.exe` (instalación por usuario, sin administrador); descárgalo desde GitHub Releases y ejecútalo si quieres probarlo. Ver [`docs/VALIDACION-WINDOWS.md`](docs/VALIDACION-WINDOWS.md).

<details>
<summary><b>Ver pasos para construir el instalador</b></summary>
<br>

```powershell
pyinstaller packaging/windows/devhub.spec   # → dist/devhub/devhub.exe (+ devhub-task.exe)
iscc packaging\windows\installer.iss        # Inno Setup 6 → dist-installer\DevHub-Setup-<versión>.exe
```

El instalador funciona **por usuario** (no pide administrador) e incluye inicio automático opcional (`HKCU\...\Run`) y acceso directo opcional.

</details>

---

## 🖥️ Sistemas operativos

| Sistema | Estado | Notas |
|---|---|---|
| 🐧 **Linux** | ✅ Probado | Entorno principal de desarrollo; primera release probada en Ubuntu 24.04 (x86_64, X11). AppImage basado en Ubuntu 22.04 (glibc 2.35) para Mint 21.x/22.x y Ubuntu 22.04+ *(pendiente de validar en máquina real)*. |
| 🪟 **Windows 10/11** | ⚠️ Experimental | Se publica instalador, **sin probar en Windows real** (el CI compila y valida el paquete; los tests de Windows bloquean la publicación). Si lo pruebas, ¡agradeceré el reporte! |
| 🍎 **macOS** / otras arquitecturas | ❌ Sin soporte | No se promete compatibilidad fuera de `x86_64`. |

---

<a id="seguridad"></a>

## 🔐 Tus datos, seguridad y privacidad

DevHub separa estrictamente **programa** y **datos personales**: los instaladores solo escriben el programa, así que tus datos sobreviven a actualizaciones y desinstalaciones.

| Sistema | ⚙️ Configuración | 💾 Datos (bóveda, tareas, historial, pósters) |
|---|---|---|
| 🐧 Linux | `~/.config/devhub/` | `~/.local/share/devhub/` |
| 🪟 Windows 10/11 | `%APPDATA%\DevHub` | `%LOCALAPPDATA%\DevHub` |

<details>
<summary><b>📄 Ver lista de ficheros</b></summary>

- `config.json`
- `vault.enc` (bóveda cifrada)
- `tasks.json`
- `media_history.json` y `watch_sessions.jsonl` (sesiones para Estadísticas; rotadas, nunca se borran)
- `media_tmdb_cache.json`, `media_poster_sources.json` y `media_posters/`
- `migration_backup/`, `migration_report*.json` y `vault_backups/` (copias automáticas verificadas de la bóveda)

</details>

> [!CAUTION]
> Nunca copies tu `vault.enc` ni tu `config.json` al repositorio. Están cubiertos por `.gitignore`.

- 🔑 La contraseña maestra **nunca se guarda en disco**; solo se deriva una clave Fernet con **PBKDF2-HMAC-SHA256** (600 000 iteraciones) y sal aleatoria de 16 bytes. `vault.enc` se escribe de forma **atómica** y con permisos privados (directorios `0700`, ficheros `0600` en Linux; ACL NTFS solo-usuario en Windows, con advertencia si no puede aplicarse).
- 🔄 La migración de rutas antiguas (`core/migration.py`) **solo copia, nunca mueve ni sobrescribe**.
- 🌐 **Red mínima y opt-in:** las Estadísticas y las velocidades de red se calculan en local y no generan tráfico. La **latencia TCP está desactivada por defecto** (solo se activa en Ajustes → Panel). El tráfico adicional es TMDB (pósters, si lo activas), las fuentes públicas de pósters sin clave (IMDb/TVmaze, solo al pulsar Descargar portadas o Re-descargar póster y si TMDB no está disponible), Open-Meteo (si lo activas), la comprobación de versiones de GitHub (solo aviso), la descarga opcional de carátulas musicales (iTunes/Deezer, solo cuando la pides) y el scrobbling opcional a ListenBrainz (solo si configuras tu token).

> [!IMPORTANT]
> **Haz copia de seguridad de tus datos antes de actualizar.** Sin la contraseña maestra, la bóveda es **irrecuperable por diseño**. No compartas tu `vault.enc` y mantén permisos `0600/0700` en tus carpetas de datos.

### 🎞️ Pósters de TMDB (opcionales)

Los pósters se descargan de [TMDB](https://www.themoviedb.org/) **solo si tú lo activas**: consigue una API key gratuita en [TMDB API settings](https://www.themoviedb.org/settings/api) y pégala en **Ajustes → Biblioteca → Clave TMDB** (con la bóveda desbloqueada). La key se guarda **cifrada dentro de tu bóveda**, nunca en `config.json`, y solo se envía a `api.themoviedb.org`.

Si no configuras clave TMDB (o TMDB no encuentra la película/serie o no tiene póster), al pulsar **Descargar portadas** o **Re-descargar póster** se buscan portadas en **fuentes públicas sin clave**: el buscador público de IMDb (películas y series) y [TVmaze](https://www.tvmaze.com/api) como respaldo para series. No se consulta nada en segundo plano ni se guardan cookies ni credenciales; solo se descarga la imagen elegida. Las búsquedas se cachean en `media_poster_sources.json` para no repetir fallos.

<sub>Este producto utiliza la API de TMDB pero no está respaldado ni certificado por TMDB. Los pósters y metadatos pertenecen a sus respectivos propietarios; IMDb y TVmaze son marcas/servicios de sus titulares.</sub>

---

## 🔄 Actualización y desinstalación

- 🔔 DevHub puede avisarte de nuevas versiones estables en GitHub (desde la bandeja → *Buscar actualizaciones…* o desde *Acerca de*). Ver [`docs/ACTUALIZAR.md`](docs/ACTUALIZAR.md).
- 🐧 **En Linux/AppImage**, el botón *Actualizar ahora* descarga la nueva versión, verifica su **SHA256** contra el publicado en la Release, conserva una copia `.bak` del anterior y ofrece reiniciar. Sin SHA256 publicado o sin permiso de escritura no instala nada.
- 🪟 **En Windows** el flujo es manual: descarga el `DevHub-Setup-<versión>.exe` de la Release y ejecútalo.
- 🗑️ La desinstalación **conserva tus datos por defecto** en ambos sistemas; bórralos a mano solo si quieres eliminarlos. Ver [`docs/DESINSTALAR.md`](docs/DESINSTALAR.md).

---

## 🧑‍💻 Para desarrolladores

- **Python 3.12+** solo para ejecutar desde código (el AppImage trae su propio CPython 3.12 standalone).
- **Linux:** bibliotecas Qt6 del sistema, normalmente ya presentes en Mint/Ubuntu: `libgl1`, `libegl1`, `libxkbcommon0`, `libdbus-1-3`, `libfontconfig1`. **Opcional:** `docker` (pestaña Docker) y `notify-send` (notificaciones).
- Las versiones exactas de distribución viven en `requirements.txt`; el detalle (y los pisos mínimos de `pyproject.toml`) están en [`docs/DEPENDENCY-MANIFEST.md`](docs/DEPENDENCY-MANIFEST.md) y [`docs/BUILDING.md`](docs/BUILDING.md) §1.
- **Idioma:** la interfaz es en español por decisión consciente (sin infraestructura i18n: no hay `QTranslator` ni literales con `tr()`). Si se añade otro idioma, el primer paso es extraer las cadenas de `ui/` con `tr()` y generar los `.ts/.qm`; hasta entonces, los textos nuevos deben ir en español, como el resto.

<details>
<summary><b>Ver estructura del proyecto</b></summary>

```
devhub/
├── main.py               # entry point Qt (QApplication + MainWindow)
├── core/                 # lógica sin UI: bóveda, monitor, Docker, TMDB,
│                         # Actividad OpenCode, migración, actualización…
├── ui/                   # MainWindow + pestañas Dashboard / Actividad /
│                         # Bóveda / Ocio y sus diálogos
├── bin/                  # CLI devhub-task y helper devhub-notify
├── packaging/            # AppImage (Linux) y PyInstaller + Inno Setup (Windows)
├── docs/                 # INSTALAR / ACTUALIZAR / DESINSTALAR / BUILDING…
├── scripts/              # herramientas de desarrollo (capturas, auditoría…)
├── assets/ licenses/     # iconos propios y textos de licencias
├── tests/                # suite pytest (unittest también funciona)
└── requirements.txt pyproject.toml
```

</details>

```bash
source venv/bin/activate
pip install --require-hashes -r requirements.txt && pip install -r requirements-dev.txt  # dev, no entra en el paquete
make test-fast                              # suite rápida (gate de CI)
python -m unittest discover -s tests -v     # alternativa con unittest
```

---

<a id="contribuir"></a>

## 🤝 Cómo contribuir

¡Toda aportación es bienvenida! Código, documentación, **pruebas en Windows**, traducciones o reportes de errores.

1. 🍴 Haz un **fork** y crea una rama descriptiva.
2. 📝 Describe el problema o la mejora en el issue/PR.
3. 🧪 Añade o actualiza tests cuando sea posible (`tests/`).
4. 🚫 No incluyas datos personales, bóvedas, API keys ni binarios generados (`dist/`, `*.AppImage`, `venv/`).
5. ✅ Ejecuta `python -m pytest tests/ -m "not slow" -q` antes de proponer cambios.

---

## 📜 Licencia

Distribuido bajo licencia **MIT**. Ver [`LICENSE`](LICENSE).
Copyright © 2026 [RubenMeju](https://github.com/RubenMeju) · versión actual: 0.6.1

Ver también el [registro de cambios](CHANGELOG.md) y la [política de seguridad](SECURITY.md).

<details>
<summary><b>Licencias de dependencias</b></summary>

- **PySide6 / Qt:** LGPL-3.0-only o GPL, a elegir. El uso por enlace dinámico/wheels exige conservar los avisos LGPL en la distribución binaria.
- **psutil:** BSD-3-Clause
- **cryptography:** Apache-2.0 o BSD-3-Clause
- **cffi (transitiva):** MIT-0
- **pycparser (transitiva):** BSD-3-Clause
- **mutagen:** GPL-2.0-or-later (lectura de tags musicales; opcional en runtime)
- Los iconos de `assets/` son propios del proyecto.
- Los pósters y metadatos de TMDB pertenecen a sus propietarios (ver sección TMDB).
- Textos completos en `licenses/` y `THIRD-PARTY-NOTICES.md`.

</details>

<div align="center">
<br>
Hecho con ☕ y Python por [RubenMeju](https://github.com/RubenMeju)

⭐ Si DevHub te resulta útil, ¡deja una estrella al repo!
</div>
