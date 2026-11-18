# devhub — Developer Hub

Centro personal para desarrolladores en escritorio Linux: monitor del sistema,
gestor de tareas, bóveda cifrada de contraseñas y centro multimedia (Ocio).
Hecho con Python + PySide6.

## Características

- **Dashboard**: métricas en vivo de CPU / RAM / GPU, top de procesos y contenedores Docker.
- **Tareas**: lista de tareas con watcher en segundo plano, historial y notificaciones de escritorio (`bin/devhub-task`, `bin/devhub-notify`).
- **Bóveda**: gestor local de contraseñas cifrado con Fernet (PBKDF2-HMAC-SHA256, 390k iteraciones). La contraseña maestra nunca se guarda en disco, archivo `vault.enc` con permisos `0600`.
- **Ocio**: biblioteca visual de películas/series locales con escaneo en segundo plano, pósters, búsqueda, historial de reproducidos y descarga de pósters desde TMDB.
- Ventana sin bordes con title-bar propia, tema oscuro y tray (`setQuitOnLastWindowClosed(False)`).

## Requisitos

- Linux con Python 3.12+
- Dependencias del sistema para Qt (en Ubuntu p. ej. `libgl`, etc.)
- Opcional: `docker` para ver contenedores, reproductor de vídeo para abrir medios

## Instalación

```bash
git clone https://github.com/<tu-usuario>/devhub.git
cd devhub

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Dependencias (`requirements.txt`):

- `PySide6>=6.5`
- `psutil>=5.9`
- `cryptography>=41.0`

## Uso

```bash
source venv/bin/activate
python main.py
```

### Configuración

La app crea automáticamente:

- Config: `~/.config/devhub/config.json`
- Datos: `~/.local/share/devhub/` (`vault.enc`, `tasks.json`, `media_history.json`, `media_posters/`, `media_tmdb_cache.json`)

Opciones destacadas en `core/config.py`:

- `monitor_interval_ms` (def. 1500), `task_poll_interval_ms` (1000)
- `media.movies_folder`, `media.series_folder`, `media.tmdb_api_key`, `media.download_posters`
- `window.width/height/min_width/min_height`

Para los pósters de TMDB: pestaña **Ocio → ajustes**, pega tu API key de [TMDB](https://www.themoviedb.org/settings/api) y activa la descarga.

## Estructura del proyecto

```
devhub/
├── main.py              # entry point Qt (QApplication + MainWindow)
├── core/
│   ├── config.py        # rutas XDG + load/save config
│   ├── monitor.py       # hilo de monitor CPU/RAM/GPU/Docker
│   ├── task_manager.py  # modelo de tareas
│   ├── tasks_watcher.py # watcher en segundo plano
│   ├── vault_manager.py # bóveda Fernet + PBKDF2
│   ├── media_manager.py # escaneo y agrupado de pelis/series
│   ├── tmdb_client.py   # cliente TMDB
│   ├── poster_downloader.py
│   └── notifications.py
├── ui/
│   ├── main_window.py   # shell + tabs
│   ├── dashboard_tab.py
│   ├── tasks_tab.py
│   ├── vault_tab.py + vault_dialogs.py
│   ├── ocio_tab.py + media_card.py + media_detail_dialog.py + poster_dialog.py + series_dialog.py
│   ├── theme.py
│   └── widgets.py       # TitleBar, CircularGauge...
├── bin/
│   ├── devhub-task      # CLI de tareas
│   └── devhub-notify    # helper de notificaciones
├── tests/
│   ├── test_task_manager.py
│   ├── test_media_titles.py
│   └── test_media_series.py
└── requirements.txt
```

## Tests

```bash
source venv/bin/activate
python -m pytest -q
# o
python -m unittest discover -s tests -v
```

## Seguridad

- Nunca se suben `vault.enc`, `config.json` ni la API key de TMDB (ver `.gitignore`).
- Si ya tienes un `vault.enc` local, no lo copies al repo.
- Revisa permisos `0600/0700` en `~/.local/share/devhub` y `~/.config/devhub`.

## Roadmap / ideas

- [ ] Capturas de pantalla en el README
- [ ] Empaquetado Flatpak / AppImage
- [ ] Export/import de la bóveda
- [ ] Atajos globales

## Licencia

Sin licencia definida por ahora. Si lo quieres open-source, añade p. ej. `MIT`.
