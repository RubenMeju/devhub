# Reconstruir DevHub y sustituir las bibliotecas Qt

Cómo obtener el código fuente correspondiente a Qt/PySide6,
reconstruir DevHub y sustituir las bibliotecas en una instalación.
No se descarga ni compila Qt en esta fase: solo se documenta.

## 1. Versiones exactas de la distribución 0.4.0 (fijadas)

Fuente de verdad: `requirements.txt` (versiones `==`, sin rangos).
No reconstruir con rangos ni con el metapaquete `PySide6` completo:
instalaría Addons/WebEngine/Pdf con módulos que DevHub no necesita.
Manifiesto con procedencias y hashes: `docs/DEPENDENCY-MANIFEST.md`.

| Componente | Versión | Licencia de distribución | Origen binario |
|---|---|---|---|
| DevHub | 0.4.0 (`core/version.py`) | MIT | este repositorio |
| CPython (intérprete, solo AppImage) | 3.12.16 | PSF-2.0 | `python-build-standalone` 20261215, `x86_64-unknown-linux-gnu-install_only_stripped` (SHA256 `482ab7e3…aad`, ver manifiesto) |
| PySide6_Essentials | 6.12.1 | LGPL-3.0-only (elegido) | `pip install PySide6_Essentials==6.12.1` (PyPI/Qt) |
| PySide6_Addons | 6.12.1 | LGPL-3.0-only (elegido; ver nota) | `pip install PySide6_Addons==6.12.1` (PyPI/Qt) |
| Shiboken6 | 6.12.1 | LGPL-3.0-only (elegido) | dependencia de Essentials (`shiboken6==6.12.1`) |
| Qt | 6.12.1 (`QtCore.qVersion()`) | LGPL-3.0-only (elegido) | dentro de los wheels de Essentials/Addons |
| FFmpeg (bundled Qt) | la que informe el backend en runtime (wheel 6.12.1: `libavcodec.so.63`, `libavformat.so.63`, `libavutil.so.61`, `libswresample.so.7`, `libswscale.so.10`) | LGPL-2.1-or-later (build LGPL de Qt) | dentro del wheel de Addons (`libav*.so`) |
| psutil | 7.2.2 | BSD-3-Clause | `pip install psutil==7.2.2` |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | `pip install cryptography==51.0.1` |
| cffi (transitiva de cryptography) | 2.1.1 | MIT-0 | `pip install cffi==2.1.1` |
| pycparser (transitiva de cffi, distribución) | 3.11 | BSD-3-Clause | `pip install pycparser==3.11` |
| mutagen | 1.47.0 | GPL-2.0-or-later | `pip install mutagen==1.47.0` (tags musicales; opcional en runtime) |

`pyproject.toml` declara solo pisos mínimos (`>=`); la distribución
usa siempre `requirements.txt`. Herramientas SOLO de desarrollo (no
redistribuidas): el Python/pip/venv de desarrollo, PyInstaller,
appimage-builder, appimagetool, Inno Setup 6, pytest/unittest.
(El CPython 3.12.16 standalone del AppImage SÍ se redistribuye: es la
fila CPython de la tabla.)

Módulos Qt usados: QtCore, QtGui, QtWidgets, QtNetwork, QtSvg
(todos *Qt Essentials*, disponibles bajo LGPL; QtSvg renderiza
`assets/devhub.svg` vía el plugin `qsvg`) más QtMultimedia y
QtMultimediaWidgets (*Qt Addons*, también disponibles bajo LGPL;
reproductor integrado) con el backend FFmpeg empaquetado por Qt
(`plugins/multimedia/libffmpegmediaplugin.so` + `libav*`/`libsw*`).
Nota Addons: el wheel trae además bindings solo-GPL (Charts, Graphs,
DataVisualization, VirtualKeyboard, HttpServer, NetworkAuth, ...) e
innecesarios (3D, Location, NFC, Serial, WebSockets, ...), y en la
6.11.3 también QtWebEngine (Chromium) y QtPdf con sus recursos
(`QtWebEngineProcess`, `.pak`, locales). La receta AppImage los PODA
del bundle (bindings, libs, plugins y qml, más proceso/recursos/
traducciones de WebEngine) con guardas `test ! -e` que fallan si
reaparecen; el spec Windows los excluye. Verificación realizada en
binario (escaneo NEEDED sin referencias rotas salvo drivers SQL
opcionales).

Además, el wheel oficial de Essentials arrastra 4 bibliotecas de
módulos solo-GPL sin bindings (Lottie, WaylandCompositor,
QmlCompiler, QuickTimeline). La receta AppImage las poda junto con
sus plugins exclusivos (ver `after_bundle`: 8 `.so`, 9 plugins y
`qml/QtWayland/Compositor`) tras verificar con `readelf` que nada
del bundle las referencia y que DevHub (widgets, sin QML, cliente
Wayland, solo SVG/PNG) no las necesita. Guardas `test ! -e` fallan
si reaparecen. Se conservan `libQt6QuickVectorImage*` y
`libQt6WaylandClient` (LGPL, necesarios).

Módulos Essentials que se conservan aunque DevHub no los importe
directamente (LGPL, sin riesgo de licencia; se mantienen para no
romper la carga dinámica de Qt): QtQml/QtQuick, QtSql, QtDBus,
QtOpenGL, QtPrintSupport, QtHelp, QtUiTools, QtTest, QtXml,
QtConcurrent y sus plugins. Si un futuro análisis demuestra que
alguno puede excluirse sin romper el arranque, documentarlo aquí.

### Restricciones del runtime Qt (histórico cp310; bundle actual cp312)

FASE FINAL (2026-11-21; pin actualizado a 6.12.1 el 2026-12-21 tras el PoC de abajo): la 6.11.3 se fijó porque la
6.12.0 pierde una referencia del singleton `True` por emisión Qt→Python
y por `disconnect(callable)` (SIGABRT sobre `_Py_TrueStruct` en CPython
3.10, reproducido con sondas puras; la 6.11.3 superó 10.000 emisiones y
desconexiones). El código conserva además las protecciones (desconexión
por handle, `setAutoDelete(False)` con liberación en GUI) de modo que
ninguna ruta repetitiva usa `disconnect(callable)`.

> **PoC 2026-12-21 (`scripts/probe_pyside_sigabrt.py`):** con CPython
> 3.10.22, la sonda (10.000 emisiones con `True` + `disconnect(callable)`
> + 3.000 `setAlpha/setPen/drawLine`) **aborta con SIGABRT en 6.12.0**
> pero **termina limpia en 6.12.1** (3/3 ejecuciones; también en
> CPython 3.12), y un subconjunto de tests de DevHub pasa sobre 6.12.1.
> Conclusión: 6.12.0 quedó atrás; el tope pasa a `<6.13` en
> `pyproject.toml`/Dependabot. La distribución **pasa a 6.12.1** con este cambio
> y se valida con la suite completa + build del AppImage en CI antes de publicar release alguna.

**Spike F4 (2026-12-21):** 6.12.1 sigue siendo la última versión del
trío en PyPI. La sonda corregida (lee la versión de los metadatos del
wheel; `PySide6.__version__` no existe en 6.12.1) pasa ×3 en CPython
3.12.16 standalone con `pip install --target` de los pins, y el
escaneo GLIBC del target da máximo 2.34 (≤ 2.35 de Jammy): el bundle
pasa a CPython 3.12 standalone sin subir la base (ver §4).

El wheel `manylinux` de PySide6 6.12.1 exige además evitar los
patrones que ya eran fatales en el bundle extraído (válidos para
cualquier 6.x; aislados con sondas mínimas):

- `QColor.setAlpha()/setAlphaF()` + `QPainter.setPen`: ~300 llamadas
  bastan para `none_dealloc`. Usar siempre `QColor(r, g, b, a)`.
- `QPainter.drawLine` en bucles de cientos de llamadas por tarjeta:
  fatal a volumen (placeholders de ~300 líneas × 1600 tarjetas).
  Usar un solo `fillRect` con `QLinearGradient` cacheado
  (`ui/theme.py: placeholder_gradient()` + `placeholder_font()`).
- Listas grandes (>~1000 dicts) por queued connection entre QThreads:
  fatal en finalización. `MediaScanThread` publica `results` por
  atributo y solo transporta el error por la señal.
- Regla general: en el bundle, ninguna tarjeta/vista puede emitir
  miles de operaciones Qt en ráfaga. (El antiguo
  `tests/test_placeholder_stress.py`, que documentaba el bug cp310,
  se retiró con el corte a cp312 de la Fase 4; las protecciones de
  código se conservan.)

El cierre del proceso usa `os._exit()` tras `app.exec()` (ver
`main.py`): con el heap ya tocado por el wheelset, la finalización del
intérprete puede abortar aun tras un apagado limpio; la salida forzada
no pierde datos (toda la persistencia es atómica y síncrona). El spike
F4 verificó ×5 salidas limpias sin `os._exit` en cp312 (widget
mínimo): su retirada queda para tras validar el bundle completo en CI.

Python de desarrollo: 3.12 (venv con pycparser 3.12).
Python del bundle AppImage: 3.12.16 standalone (python-build-standalone,
baseline x86_64; GLIBC máximo 2.17 en el intérprete y 2.34 en las
wheels, verificado por escaneo en el spike F4). La distribución mantiene
`pycparser==3.11` (pura Python, verificada bajo cp312 en el spike; el
pin ya no lo impone el intérprete del bundle) y añade la plataforma
`manylinux_2_34` (las ruedas Qt 6.12.1 son `...-manylinux_2_34`).
Ver `packaging/linux/AppImageBuilder.yml`.

## 2. Fuentes oficiales del código fuente correspondiente

Sin modificaciones propias: los wheels se usan tal cual salen de PyPI.
El "código fuente correspondiente" es el de los proyectos originales.

- PySide6/Shiboken6 6.12.1:
  - https://code.qt.io/cgit/pyside/pyside-setup.git/ (etiqueta de la 6.12.1)
  - https://pypi.org/project/PySide6-Essentials/6.12.1/ (sdists y wheels)
  - Docs: https://doc.qt.io/qtforpython/
- Qt 6.12.1:
  - https://code.qt.io/cgit/qt/qt5.git/ (supermódulo, etiqueta de la 6.12.1)
  - https://download.qt.io/official_releases/qt/6.11/
  - Licencias en Qt: https://doc.qt.io/qt-6/licensing.html
- CPython 3.12.16 (solo bundle AppImage):
  https://github.com/astral-sh/python-build-standalone (release
  20261215, `cpython-3.12.16+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`,
  SHA256 fijado en la receta AppImage); fuentes CPython en
  https://github.com/python/cpython (etiqueta v3.12.16).
- psutil 7.2.2: https://github.com/giampaolo/psutil (etiqueta release-7.2.2)
- cryptography 51.0.1: https://github.com/pyca/cryptography
- cffi 2.1.1: https://github.com/python-cffi/cffi
- pycparser 3.11 (distribución) / 3.12 (desarrollo):
  https://github.com/eliben/pycparser
- mutagen 1.47.0: https://github.com/quodlibet/mutagen
- Textos LGPL/GPL en este repo: `licenses/LGPL-3.0-only.txt`,
  `licenses/GPL-3.0-only.txt` (descargados de https://www.gnu.org/licenses/).
- Resumen de obligaciones: https://www.qt.io/development/open-source-lgpl-obligations

### Cómo identificar la versión de Qt utilizada

1. En ejecución: el diálogo "Acerca de" muestra `Qt {qVersion} /
   PySide6 {__version__}` leídos en runtime.
2. En el bundle: `PySide6*/METADATA` (`pyside6_essentials-6.12.1.dist-info`)
   y `QtCore.qVersion()`.
3. En el repo: `requirements.txt` (fijado `==`).

### Hashes de los wheels (pendiente de registrar)

No se inventan hashes SHA256 en esta fase. Al reconstruir, el
responsable del build debe registrar los hashes reales y archivarlos
junto al binario (p. ej. `SHA256.txt` como en `dist/`):

```bash
pip download --no-deps --only-binary=:all -r requirements.txt -d ./wheels-fijados
sha256sum ./wheels-fijados/* > SHA256-wheels.txt
pip hash ./wheels-fijados/*
```

Con esos hashes, cualquier tercero puede comprobar que los binarios
corresponden a los wheels oficiales de PyPI.

### Cómo facilitar el acceso al código fuente correspondiente

A los destinatarios del binario se les entrega este mismo fichero
(`docs/BUILDING.md` viaja DENTRO de ambos paquetes: AppImage en
`usr/share/doc/devhub/` y `usr/src/devhub/docs/`; Windows en
`docs\` junto al `.exe`), más `THIRD-PARTY-NOTICES.md` con las
versiones y orígenes. Quien reconstruya sigue el §3-§5. No se ofrece
un espejo propio de Qt: se remite a los orígenes oficiales de arriba,
que son el código fuente correspondiente al no haber modificaciones.

## 3. Reconstruir DevHub desde fuente (Linux)

```bash
git clone https://github.com/RubenMeju/devhub.git
cd devhub
python3 -m venv venv
venv/bin/pip install --require-hashes -r requirements.txt
venv/bin/python main.py                 # ejecutar
venv/bin/python -m unittest discover -s tests -v
```

Comprobación de versión Qt tras instalar:

```bash
venv/bin/python -c "from PySide6 import QtCore; print(QtCore.qVersion())"
# esperado: 6.12.1
```

## 4. Reconstruir el AppImage (Linux, Jammy)

Base de construcción: **Ubuntu 22.04 (Jammy)** en contenedor Docker
(glibc 2.35 del bundle; el host puede ser más nuevo). `appimage-builder`
se instala vía pip con `packaging==21.3` (las `packaging>=22` rechazan
versiones Debian como `1.21.1ubuntu2` y rompen el despliegue apt).

```bash
git archive HEAD -o /tmp/devhub-head.tar.gz   # siempre desde HEAD
docker run --rm --privileged \
  -v /tmp/devhub-head.tar.gz:/src/devhub-head.tar.gz \
  ubuntu:22.04 bash -c '
  export DEBIAN_FRONTEND=noninteractive
  apt-get update && apt-get install -y \
    python3-pip squashfs-tools file git wget fuse libfuse2 patchelf \
    zsync desktop-file-utils gtk-update-icon-cache
  python3 -m pip install "packaging==21.3" appimage-builder
  mkdir -p /build && cd /build && tar xzf /src/devhub-head.tar.gz
  appimage-builder --recipe packaging/linux/AppImageBuilder.yml --skip-test
  cp ./*.AppImage ./*.zsync /out/'
```

El artefacto canónico se llama `DevHub-<versión>-x86_64.AppImage`
(igual que el futuro asset de la Release). Los candidatos locales usan
sufijo (`-rc1`) para no sobrescribir el histórico de `dist/`.

Qué hace la receta:

1. Instala libs base vía apt (Jammy), más `libpulse0`
   y `libasound2` (audio del reproductor). El Python del bundle NO
   viene de apt: la receta descarga CPython 3.12.16 standalone
   (python-build-standalone, URL+SHA256 fijados) y lo extrae en
   `AppDir/usr/`; el Python de sistema solo ejecuta appimage-builder.
2. `AppDir/usr/bin/python3.12 -m pip install --target AppDir/usr/lib/python3.12/site-packages -r requirements.txt`
   (fijado `==`, ruedas `cp312` compatibles con glibc 2.35;
   instala Essentials + Addons — este último solo por QtMultimedia).
3. Guardas de presencia Multimedia/FFmpeg y de ausencia de WebEngine/Pdf
   (nunca instalados).
4. Poda Addons (bindings, libs, plugins, qml no usados) + poda de
   plugins/qml huérfanos con dependencias rotas (Pdf, Quick3D,
   StateMachine, VirtualKeyboard, diseñador...); guardas `test ! -e`.
5. Copia `main.py core ui bin assets` a `AppDir/usr/src/devhub/`.
6. Copia materiales legales + este BUILDING.md a
   `AppDir/usr/src/devhub/{licenses/,docs/}` y
   `AppDir/usr/share/doc/devhub/`.
7. Icono en `usr/share/icons/hicolor/...` (el bundler no mira la raíz)
   y en `AppDir/devhub.svg`; expone Qt de los wheels vía
   `LD_LIBRARY_PATH` / `QT_PLUGIN_PATH` (sin mezclar Qt del sistema).
   Ver `packaging/linux/AppRun.sh`.

Verificación post-build obligatoria: arranque, `ldd` sin `not found`
(salvo drivers SQL opcionales), reproductor con A/V, escaneo grande,
cierre limpio con código 0 y SHA256 registrado.

## 5. Reconstruir en Windows (onedir, sin onefile)

En Windows 10/11 con Python 3.12 y PyInstaller 6+ (el CI usa
`windows-2025`):

```bat
pip install --require-hashes -r requirements.txt
pip install pyinstaller
python -m PyInstaller --noconfirm --clean packaging\windows\devhub.spec
```

Salida: `dist\devhub\devhub.exe` (+ `devhub-task.exe`, carpeta onedir).
PyInstaller 6 coloca los datas y DLLs en `dist\devhub\_internal\`;
el diálogo Acerca de busca los materiales legales junto al `.exe`,
en `_internal\` y en `sys._MEIPASS`, así que ambas disposiciones valen.
Verificación pendiente tras compilar: listar `dist\devhub` y confirmar
que no hay `Qt{Charts,Graphs,DataVisualization,VirtualKeyboard,
HttpServer,NetworkAuth,WebEngine,Pdf}*` ni `PySide6\QtCharts*.pyd`,
y que `LICENSE`, `THIRD-PARTY-NOTICES.md`, `licenses\` y `docs\`
están presentes. El job `build-windows` del CI hace esta comprobación
de forma bloqueante y sube el `.exe` del instalador + `SHA256-windows.txt`.
El instalador:

```bat
iscc packaging\windows\installer.iss
```

Salida: `dist-installer\DevHub-Setup-<versión>.exe`.
Requiere variable de entorno `DEVHUB_VERSION` (si no, "0.0.0-dev").

El paquete conserva el modo **onedir**: las DLL de Qt/PySide6 quedan
como ficheros separados junto al `.exe`, lo que permite su sustitución.
No convertir a onefile.

## 6. Sustituir las bibliotecas Qt en una instalación

> Estado: procedimiento documentado pero **pendiente de validación
> experimental en Windows real y en AppImage extraído**. No afirmar
> cumplimiento del requisito 4(d) LGPL hasta comprobarlo.

### 6.1 AppImage

El AppImage monta un SquashFS de solo lectura en ejecución; la
sustitución directa dentro del `.AppImage` no es posible sin
reempaquetar. Vías LGPL 4(d)(0)/4(d)(1):

- Opción A (recomendada, mecanismo de biblioteca compartida):
  1. Extraer: `DevHub-*.AppImage --appimage-extract`
  2. Sustituir `squashfs-root/usr/lib/python3.12/site-packages/PySide6/`
      por una compilación compatible (misma versión mayor, ABI manylinux,
      Qt 6.11.x interface-compatible).
  3. Reempaquetar con `appimage-builder` o `appimagetool`.
- Opción B (recombinación):
  usar el código de DevHub (MIT, en el repo y en
  `usr/src/devhub/` del paquete) + este BUILDING.md
  + fuente Qt/PySide6 (§2) para generar un AppImage propio.

Limitación: el usuario necesita herramientas (appimagetool) y una
compilación Qt/PySide6 compatible con glibc 2.35 / Python 3.12.

### 6.2 Windows onedir

1. Cerrar DevHub por completo (bandeja → "Salir completamente").
2. Copia de seguridad de `C:\...\DevHub\` (o `%LOCALAPPDATA%\Programs\DevHub\`).
3. Sustituir las DLL/PYD de Qt/PySide6 (`PySide6\Qt*.dll`,
   `shiboken6\*.pyd`, plugins en `PySide6\Qt\plugins\`) por una
   compilación compatible con la misma versión de Python y MSVC.
4. Reiniciar `devhub.exe`. Si la ABI es compatible, la app debe arrancar
   sin reinstalar.

Limitaciones: debe respetarse la versión de Python embebida y el
compilador MSVC; una compilación incompatible hará fallar el arranque.
El modo onedir se conserva precisamente para no impedir esta operación;
no convertir a onefile.

## 7. Qué NO cambia al reempaquetar

- Formato de la bóveda (`vault.enc`, Fernet + PBKDF2): intacto.
- Rutas de datos personales (`~/.config/devhub`,
  `~/.local/share/devhub` en Linux; `%APPDATA%\DevHub`,
  `%LOCALAPPDATA%\DevHub` en Windows): fuera del paquete.
- Instancia única, bandeja, cuatro pestañas: sin cambios funcionales.
- Los materiales legales deben re-incluirse en cada reempaquetado
  (la receta y el spec ya los copian; este fichero viaja con ellos).

## 8. Pendiente de validación real

- Arranque y cuatro pestañas en Windows 10/11 real.
- Exclusión efectiva de Addons/WebEngine/Pdf en el onedir compilado.
- Sustitución Qt experimental (AppImage extraído y onedir Windows).
- Registro de hashes SHA256 de los wheels usados en la reconstrucción.
- Instalación/desinstalación y persistencia de datos.
- Ver `docs/VALIDACION-WINDOWS.md` para el protocolo paso a paso.
