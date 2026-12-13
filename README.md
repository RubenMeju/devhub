<div align="center">
<!-- Logo: assets/devhub.svg (también hay PNGs 16–256 e ICO en assets/) -->
<!-- <img src="assets/devhub.svg" alt="DevHub" width="120" /> -->
 
# 🧰 DevHub
 
**Tu centro de mando personal para el escritorio**
 
Monitor del sistema · Gestor de tareas · Bóveda cifrada · Centro multimedia
 
<br>
[![Licencia: MIT](https://img.shields.io/badge/Licencia-MIT-green.svg?style=for-the-badge)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![PySide6](https://img.shields.io/badge/UI-PySide6%20(Qt6)-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://doc.qt.io/qtforpython-6/)
[![Linux](https://img.shields.io/badge/Linux-probado-FCC624?style=for-the-badge&logo=linux&logoColor=black)](#-sistemas-operativos)
[![Windows](https://img.shields.io/badge/Windows-experimental-0078D6?style=for-the-badge&logo=windows&logoColor=white)](#-sistemas-operativos)
[![PRs welcome](https://img.shields.io/badge/PRs-bienvenidos-brightgreen?style=for-the-badge)](#-cómo-contribuir)
 
[**Características**](#-características) ·
[**Instalación**](#-instalación) ·
[**Seguridad**](#-bóveda-y-seguridad) ·
[**Contribuir**](#-cómo-contribuir)
 
<br>
<!-- 📸 Añade aquí una captura o GIF de la app: -->
<!-- <img src="docs/screenshots/dashboard.png" alt="Dashboard de DevHub" width="85%" /> -->
 
</div>
---
 
## 💡 Sobre DevHub
 
DevHub nació como un proyecto personal para reunir en **una sola aplicación** lo que uso cada día: monitorización del sistema, gestión de tareas, almacenamiento seguro de información y organización multimedia.
 
Lo comparto públicamente por si le resulta útil a alguien más. Eres libre de **usarlo, modificarlo, adaptarlo o mejorarlo** dentro de los términos de su licencia, y cualquier aportación, sugerencia o corrección de errores es bienvenida. 💚
 
> Hecho con **Python + PySide6**.
 
---
 
## ✨ Características
 
<table>
<tr>
<td width="50%" valign="top">
### 📊 Dashboard
Métricas en vivo de **CPU / RAM / GPU**, top de procesos, contenedores **Docker** (si está disponible, con iniciar/parar/reiniciar y logs), estado de **discos**, estado de **red** (velocidades locales + latencia TCP opt-in) y **meteorología** (Open-Meteo, solo lectura).

</td>
<td width="50%" valign="top">
### ✅ Actividad
Experiencia **OpenCode**: sesiones, tareas `todo` por sesión y uso de suscripción Go.
🔒 Solo metadatos y agregados; **nunca** prompts, transcripciones, argumentos ni diffs.
La CLI `bin/devhub-task` sigue disponible para tareas manuales.
 
</td>
</tr>
<tr>
<td width="50%" valign="top">
### 🔐 Bóveda
Gestor local de contraseñas cifrado con **Fernet** (PBKDF2-HMAC-SHA256, 390 000 iteraciones).
La contraseña maestra **nunca se guarda en disco** y `vault.enc` se escribe de forma atómica y con permisos privados.
 
</td>
<td width="50%" valign="top">
### 🎬 Ocio
Biblioteca visual de películas y series locales: escaneo en segundo plano, pósters, búsqueda, continuar viendo / historial / **Novedades** (estrenos TMDB), **reproductor integrado** (QtMultimedia + backend FFmpeg incluido en el bundle Qt) con **tarjeta del siguiente capítulo y autoplay** (cuenta atrás de 8 s cancelable, desactivable en Ajustes → Multimedia), **Estadísticas** locales de visionado (horas, rachas, semana) y descarga opcional de pósters desde **TMDB**.

</td>
</tr>
</table>
🪟 Además: ventana sin bordes con title-bar propia, **tema oscuro** y **bandeja del sistema**.
 
---
 
## 🖥️ Sistemas operativos
 
| Sistema | Estado | Notas |
|---|:---:|---|
| 🐧 **Linux** | ✅ Probado | Entorno principal de desarrollo. Primera release probada en **Ubuntu 24.04 (x86_64, X11)**. AppImage basado en Ubuntu 22.04 (glibc 2.35) para compatibilidad con Mint 21.x/22.x y Ubuntu 22.04+ *(pendiente de validar en máquina real)*. CI construye y testea en `ubuntu-22.04` (ver `.github/workflows/release.yml`). |
| 🪟 **Windows 10 / 11** | ⚠️ Experimental | Se publica un instalador experimental, pero **no ha sido probado ni validado en Windows real; la compatibilidad no está garantizada**. El CI (`windows-latest`) compila y valida el onedir y el instalador; los tests de Windows aún no bloquean el artefacto. Si lo pruebas, ¡agradeceré el reporte! Ver [`docs/VALIDACION-WINDOWS.md`](docs/VALIDACION-WINDOWS.md). |
| 🍎 **macOS** / otras arquitecturas | ❌ Sin soporte | No se promete compatibilidad con macOS ni con arquitecturas distintas de `x86_64`. |
 
---
 
## 📦 Requisitos
 
- **Python 3.10+** (desarrollo actual con Python 3.12).
- Dependencias fijadas en `requirements.txt` para distribución; `pyproject.toml` declara solo pisos mínimos (ver `docs/BUILDING.md` §1 y `docs/DEPENDENCY-MANIFEST.md`).
<details>
<summary>📚 <b>Ver versiones fijadas</b></summary>
| Paquete | Versión |
|---|---|
| `PySide6_Essentials` | 6.11.3 |
| `PySide6_Addons` | 6.11.3 |
| `shiboken6` | 6.11.3 |
| `psutil` | 7.2.2 |
| `cryptography` | 50.0.2 |
| `cffi` | 2.1.1 |
| `pycparser` | 3.11 |
 
</details>
- **Linux:** bibliotecas del sistema para Qt6 (normalmente ya presentes en Mint/Ubuntu): `libgl1`, `libegl1`, `libxkbcommon0`, `libdbus-1-3`, `libfontconfig1`.
- **Opcional:** `docker` (pestaña Docker), un reproductor de vídeo externo y `notify-send` (notificaciones en Linux).
---
 
## 🚀 Instalación
 
### 🐧 Linux
 
#### Opción A: AppImage *(recomendada)*
 
```bash
# 1. Descarga DevHub-<versión>-x86_64.AppImage desde GitHub Releases
# 2. Hazlo ejecutable
chmod +x DevHub-*.AppImage
# 3. Ejecútalo desde cualquier carpeta (no requiere instalación)
./DevHub-*.AppImage
```
 
💡 Opcional: activa *Iniciar con el sistema* desde la bandeja (crea `~/.config/autostart/devhub.desktop`).
 
#### Opción B: desde el código fuente
 
```bash
git clone https://github.com/RubenMeju/devhub.git
cd devhub
 
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py
```
 
📖 Más detalles en [`docs/INSTALAR.md`](docs/INSTALAR.md).
 
### 🪟 Windows
 
> [!WARNING]
> **Empaquetado y adaptación preliminar implementados, pero no probados ni validados en Windows real. La compatibilidad no está garantizada.** No se afirma que el instalador funcione, ni que la bandeja, el autostart, la instancia única o las ACL NTFS funcionen.

La Release incluye `DevHub-Setup-<versión>.exe` como **experimental**. Descárgalo desde GitHub Releases y ejecuta el asistente; instala solo para tu usuario.

<details>
<summary><b>Ver pasos para construir el instalador</b></summary>
<br>
1. Construye con PyInstaller instalado:
```powershell
pyinstaller packaging/windows/devhub.spec
```
   → `dist/devhub/devhub.exe` (+ `devhub-task.exe`)
 
2. Genera el instalador con Inno Setup 6:
```powershell
iscc packaging\windows\installer.iss
```
   → `dist-installer\DevHub-Setup-<versión>.exe`
 
3. El instalador funciona **por usuario** (no pide administrador) e incluye inicio automático opcional (`HKCU\...\Run`) y acceso directo opcional.
La Release publica también `DevHub-Setup-<versión>.exe`; descárgalo y sigue el asistente. Ver [`docs/INSTALAR.md`](docs/INSTALAR.md).
 
</details>
---
 
## 🗂️ Dónde viven tus datos
 
DevHub separa estrictamente **programa** y **datos personales**. Los instaladores solo escriben el programa: tus datos sobreviven a actualizaciones y desinstalaciones.
 
| Sistema | ⚙️ Configuración | 💾 Datos (bóveda, tareas, historial, pósters) |
|---|---|---|
| 🐧 Linux | `~/.config/devhub/` | `~/.local/share/devhub/` |
| 🪟 Windows 10/11 | `%APPDATA%\DevHub` | `%LOCALAPPDATA%\DevHub` |
 
<details>
<summary><b>📄 Ver lista de ficheros</b></summary>
- `config.json`
- `vault.enc` (bóveda cifrada)
- `tasks.json`
- `media_history.json`
- `watch_sessions.jsonl` (sesiones de visionado para Estadísticas; rotadas como `watch_sessions.AAAA-MM-DD-HHMMSS.jsonl`, nunca se borran)
- `media_tmdb_cache.json`
- `media_posters/`
- `migration_backup/`
- `migration_report*.json`
- `vault_backups/` (copias automáticas verificadas de la bóveda)
 
</details>
> [!CAUTION]
> Nunca copies tu `vault.enc` ni tu `config.json` al repositorio. Están cubiertos por `.gitignore`.
 
---
 
## 🔐 Bóveda y seguridad
 
- 🔑 La contraseña maestra **nunca se guarda en disco**; solo se deriva una clave Fernet con **PBKDF2-HMAC-SHA256** (390 000 iteraciones) y sal aleatoria de 16 bytes.
- 📦 `vault.enc` contiene un sobre JSON con parámetros KDF + token cifrado, escrito de forma **atómica** y con permisos privados.
- 🛡️ **Permisos:** directorios `0700` y ficheros `0600` en Linux; ACL NTFS solo-usuario en Windows (con advertencia visible si no puede aplicarse).
- 🔄 La migración de rutas antiguas (`core/migration.py`) **solo copia, nunca mueve ni sobrescribe**: ante dos `vault.enc` distintas se detiene y pide tu decisión.
> [!IMPORTANT]
> **Haz copia de seguridad de tus datos antes de actualizar.** Sin la contraseña maestra, la bóveda es **irrecuperable por diseño**. No compartas tu `vault.enc` y mantén permisos `0600/0700` en tus carpetas de datos.
 
---
 
## 🎞️ Configuración de TMDB
 
Los pósters se descargan de [TMDB](https://www.themoviedb.org/) **solo si tú lo activas**:
 
1. Consigue una API key gratuita en [TMDB API settings](https://www.themoviedb.org/settings/api).
2. En DevHub ve a **Ocio → ajustes**, pega la key y activa la descarga.
3. La key se guarda **cifrada dentro de tu bóveda** (`vault.enc`, sección privada `app_data.tmdb.api_key`) y solo se envía a `api.themoviedb.org`. Nunca se incluye en el repositorio ni se guarda en `config.json` (las versiones antiguas que la guardaban ahí se migran automáticamente).
<sub>Este producto utiliza la API de TMDB pero no está respaldado ni certificado por TMDB. Los pósters y metadatos pertenecen a sus respectivos propietarios.</sub>
 
---
 
## 🔄 Actualización y desinstalación
 
- 🔔 **Comprobación de versiones (solo aviso):** DevHub puede consultar el último Release estable en GitHub (`core/update_check.py` + `core/update_worker.py`) y mostrarte un diálogo con la novedad, fecha y notas, con botones para descargar manualmente (AppImage en Linux, instalador `.exe` en Windows) o ver la Release. **No descarga, ejecuta ni instala nada por sí mismo.** Incluye caché, omisión de versiones y comprobación manual (bandeja → *Buscar actualizaciones…*, o desde *Acerca de*). Ver [`docs/ACTUALIZAR.md`](docs/ACTUALIZAR.md).
- 🚫 **No existe actualizador automático.** Una "actualización con un clic" sería trabajo futuro, con verificación de firma y hash, aún no implementado.
- 🗑️ **Desinstalación:** conserva tus datos por defecto en ambos sistemas. Bórralos a mano solo si quieres eliminarlos definitivamente. Ver [`docs/DESINSTALAR.md`](docs/DESINSTALAR.md).

## 🔒 Privacidad de red y estadísticas

- Las **Estadísticas** se calculan solo con datos locales (`watch_sessions.jsonl` + `media_history.json`); nada sale de tu máquina.
- Las **velocidades de red** se miden con contadores locales (`psutil`); no generan tráfico.
- La **latencia** está **desactivada por defecto** (opt-in en Ajustes → Red): solo cuando la activas, DevHub abre una conexión TCP vacía (sin enviar datos) al host y puerto que indiques, cada ~5 s. Sin host configurado no hay ninguna conexión.
- El resto del tráfico existente no cambia: solo TMDB (pósters, si lo activas), Open-Meteo (si lo activas) y la comprobación de versiones de GitHub (solo aviso).
---
 
## 🧱 Estructura del proyecto
 
<details>
<summary><b>Ver árbol de carpetas</b></summary>
```
devhub/
├── main.py              # entry point Qt (QApplication + MainWindow)
├── core/
│   ├── config.py config_lock.py  # rutas XDG/APPDATA + load/save config + lock
│   ├── monitor.py drives_info.py drives_worker.py storage_info.py  # CPU/RAM/GPU/Docker + discos
│   ├── netstats.py net_latency.py docker_actions.py  # red local + sonda TCP opt-in + control Docker
│   ├── watch_sessions.py stats.py  # sesiones de visionado + estadísticas locales
│   ├── weather_client.py weather_cache.py  # meteorología Open-Meteo (solo lectura)
│   ├── task_manager.py tasks_watcher.py  # modelo de tareas manuales (headless)
│   ├── vault_manager.py vault_backup.py  # bóveda Fernet + PBKDF2 + backups
│   ├── media_manager.py image_pipeline.py row_model.py  # escaneo y agrupado de pelis/series + historial + caché TMDB
│   ├── tmdb_client.py tmdb_provider.py tmdb_key_store.py tmdb_novedades.py  # TMDB (clave en bóveda)
│   ├── tmdb_legacy_migration.py tmdb_worker_registry.py
│   ├── poster_downloader.py
│   ├── opencode_source.py opencode_cache.py opencode_usage.py  # Actividad (solo metadatos)
│   ├── notifications.py
│   ├── platform_utils.py # rutas/terminal/shell por SO
│   ├── autostart.py singleinstance.py filelock.py
 │   ├── migration.py update_check.py update_worker.py updater.py version.py  # versión actual: 0.2.0
│   ├── history_progress.py
├── ui/                  # MainWindow + 4 pestañas: Dashboard (dashboard_tab + drives_widget + weather_widget),
│                        # Actividad (opencode_tab), Bóveda (vault_tab + vault_dialogs), Ocio
│                        # (ocio_tab + ocio_home + ocio_topbar + stats_view + media_card + rail_widget + player_widget + player_overlay + diálogos),
│                        # además: theme, tray, settings_dialog, about, update_dialog, shortcuts, tasks_components, widgets, docker_logs_dialog
├── bin/
│   ├── devhub-task     # CLI de tareas
│   └── devhub-notify   # helper de notificaciones
├── packaging/
│   ├── linux/           # AppImageBuilder.yml, AppRun.sh, launcher, .desktop
│   └── windows/         # devhub.spec (PyInstaller), installer.iss (Inno Setup)
├── docs/                # INSTALAR / ACTUALIZAR / DESINSTALAR / BUILDING /
│                        # VALIDACION-WINDOWS / DEPENDENCY-MANIFEST
├── assets/              # iconos propios (devhub.svg, devhub-*.png 16–256, devhub.ico)
├── licenses/            # textos LGPL-3.0-only y GPL-3.0-only
├── tests/               # ~95 ficheros test_*.py + helpers.py (unittest; pytest recomendado)
├── requirements.txt pyproject.toml
├── THIRD-PARTY-NOTICES.md
└── LICENSE
```
 
</details>
---
 
## 🧪 Tests

```bash
source venv/bin/activate
pip install pytest pytest-xdist  # solo desarrollo, no entra en el paquete
python -m pytest tests/ -m "not slow" -q   # gate rápido (CI bloqueante)
python -m pytest tests/ -m "slow" -q       # integración pesada (informativa)
# o la suite completa con unittest:
python -m unittest discover -s tests -v
```
 
Sin `venv` activo también puedes validar la sintaxis con `python3 -m py_compile`.
 
---
 
## 🤝 Cómo contribuir
 
¡Toda aportación es bienvenida! Código, documentación, **pruebas en Windows**, traducciones o reportes de errores.
 
1. 🍴 Haz un **fork** y crea una rama descriptiva.
2. 📝 Describe el problema o la mejora en el issue/PR.
3. 🧪 Añade o actualiza tests cuando sea posible (`tests/`).
4. 🚫 No incluyas datos personales, bóvedas, API keys ni binarios generados (`dist/`, `*.AppImage`, `venv/`).
5. ✅ Ejecuta `python -m pytest -q` antes de proponer cambios.
---
 
## 📜 Licencia
 
Distribuido bajo licencia **MIT**. Ver [`LICENSE`](LICENSE).
Copyright © 2026 [RubenMeju](https://github.com/RubenMeju).
 
<details>
<summary><b>Licencias de dependencias</b></summary>
- **PySide6 / Qt:** LGPL-3.0-only o GPL, a elegir. El uso por enlace dinámico/wheels exige conservar los avisos LGPL en la distribución binaria.
- **psutil:** BSD-3-Clause
- **cryptography:** Apache-2.0 o BSD-3-Clause
- **cffi (transitiva):** MIT-0
- **pycparser (transitiva):** BSD-3-Clause
- Los iconos de `assets/` son propios del proyecto.
- Los pósters y metadatos de TMDB pertenecen a sus propietarios (ver sección TMDB).
- Textos completos en `licenses/` y `THIRD-PARTY-NOTICES.md`.
</details>
<div align="center">
<br>
Hecho con ☕ y Python por [RubenMeju](https://github.com/RubenMeju)
 
⭐ Si DevHub te resulta útil, ¡deja una estrella al repo!
 
</div>
 