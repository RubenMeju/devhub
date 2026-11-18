# Reconstruir DevHub y sustituir las bibliotecas Qt

Cómo obtener el código fuente correspondiente a Qt/PySide6,
reconstruir DevHub y sustituir las bibliotecas en una instalación.
No se descarga ni compila Qt en esta fase: solo se documenta.

## 1. Versiones exactas de la distribución 0.1.0 (fijadas)

Fuente de verdad: `requirements.txt` (versiones `==`, sin rangos).
No reconstruir con rangos ni con el metapaquete `PySide6` completo:
instalaría Addons/WebEngine/Pdf con módulos que DevHub no necesita.
Manifiesto con procedencias y hashes: `docs/DEPENDENCY-MANIFEST.md`.

| Componente | Versión | Licencia de distribución | Origen binario |
|---|---|---|---|
| DevHub | 0.1.0 (`core/version.py`) | MIT | este repositorio |
| PySide6_Essentials | 6.12.0 | LGPL-3.0-only (elegido) | `pip install PySide6_Essentials==6.12.0` (PyPI/Qt) |
| Shiboken6 | 6.12.0 | LGPL-3.0-only (elegido) | dependencia de Essentials (`shiboken6==6.12.0`) |
| Qt | 6.12.0 (`QtCore.qVersion()`) | LGPL-3.0-only (elegido) | dentro del wheel de Essentials |
| psutil | 7.2.2 | BSD-3-Clause | `pip install psutil==7.2.2` |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause | `pip install cryptography==50.0.2` |
| cffi (transitiva de cryptography) | 2.1.1 | MIT-0 | `pip install cffi==2.1.1` |
| pycparser (transitiva de cffi, distribución) | 3.11 | BSD-3-Clause | `pip install pycparser==3.11` |

`pyproject.toml` declara solo pisos mínimos (`>=`); la distribución
usa siempre `requirements.txt`. Herramientas SOLO de desarrollo (no
redistribuidas): Python, pip/venv, PyInstaller, appimage-builder,
appimagetool, Inno Setup 6, pytest/unittest.

Módulos Qt usados: QtCore, QtGui, QtWidgets, QtNetwork, QtSvg
(todos *Qt Essentials*, disponibles bajo LGPL; QtSvg renderiza
`assets/devhub.svg` vía el plugin `qsvg`).
Excluidos a propósito (Addons/WebEngine/Pdf, varios solo-GPL):
QtCharts, QtGraphs, QtDataVisualization, QtVirtualKeyboard,
QtHttpServer, QtNetworkAuth, QtMultimedia, QtPdf, QtWebEngine*,
Qt3D*, QtLocation, QtSensors, QtSerialPort/Bus, QtWebSockets,
QtWebChannel, QtWebView, QtTextToSpeech, QtScxml, QtStateMachine,
QtBluetooth, QtNfc, QtPositioning. Verificación pendiente en binario
(la receta AppImage falla si detecta esos bindings; el spec Windows
los excluye; comprobar el listado tras compilar, no darlo por hecho).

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

Python de desarrollo: 3.12 (venv con pycparser 3.12).
Python del bundle AppImage: 3.10 (Jammy), por eso la distribución fija
`pycparser==3.11` (3.12 exige Python >=3.11) y añade la plataforma
`manylinux_2_34` (las ruedas Qt 6.12 son `...-manylinux_2_34`).
Ver `packaging/linux/AppImageBuilder.yml`.

## 2. Fuentes oficiales del código fuente correspondiente

Sin modificaciones propias: los wheels se usan tal cual salen de PyPI.
El "código fuente correspondiente" es el de los proyectos originales.

- PySide6/Shiboken6 6.12.0:
  - https://code.qt.io/cgit/pyside/pyside-setup.git/ (etiqueta de la 6.12.0)
  - https://pypi.org/project/PySide6-Essentials/6.12.0/ (sdists y wheels)
  - Docs: https://doc.qt.io/qtforpython/
- Qt 6.12.0:
  - https://code.qt.io/cgit/qt/qt5.git/ (supermódulo, etiqueta de la 6.12.0)
  - https://download.qt.io/official_releases/qt/6.12/
  - Licencias en Qt: https://doc.qt.io/qt-6/licensing.html
- psutil 7.2.2: https://github.com/giampaolo/psutil (etiqueta release-7.2.2)
- cryptography 50.0.2: https://github.com/pyca/cryptography
- cffi 2.1.1: https://github.com/python-cffi/cffi
- pycparser 3.11 (distribución) / 3.12 (desarrollo):
  https://github.com/eliben/pycparser
- Textos LGPL/GPL en este repo: `licenses/LGPL-3.0-only.txt`,
  `licenses/GPL-3.0-only.txt` (descargados de https://www.gnu.org/licenses/).
- Resumen de obligaciones: https://www.qt.io/development/open-source-lgpl-obligations

### Cómo identificar la versión de Qt utilizada

1. En ejecución: el diálogo "Acerca de" muestra `Qt {qVersion} /
   PySide6 {__version__}` leídos en runtime.
2. En el bundle: `PySide6*/METADATA` (`pyside6_essentials-6.12.0.dist-info`)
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
venv/bin/pip install -r requirements.txt
venv/bin/python main.py                 # ejecutar
venv/bin/python -m unittest discover -s tests -v   # 75 tests
```

Comprobación de versión Qt tras instalar:

```bash
venv/bin/python -c "from PySide6 import QtCore; print(QtCore.qVersion())"
# esperado: 6.12.0
```

## 4. Reconstruir el AppImage (Linux, Jammy)

Requiere `appimage-builder` en el host. No construir en esta fase.

```bash
appimage-builder --recipe packaging/linux/AppImageBuilder.yml --skip-test
```

Qué hace la receta:

1. Instala Python 3.10 + libs base vía apt (Jammy).
2. `pip install --target AppDir/usr/lib/python3.10/site-packages -r requirements.txt`
   (fijado `==`, con ruedas `manylinux` compatibles con glibc 2.35;
   instala Essentials, sin Addons/WebEngine/Pdf).
3. Guarda anti-Addons: falla si aparecen bindings excluidos
   (QtCharts, QtGraphs, QtDataVisualization, QtVirtualKeyboard,
   QtHttpServer, QtNetworkAuth, QtWebEngineCore, QtPdf).
4. Copia `main.py core ui bin assets` a `AppDir/usr/src/devhub/`.
5. Copia materiales legales + este BUILDING.md a
   `AppDir/usr/src/devhub/{licenses/,docs/}` y
   `AppDir/usr/share/doc/devhub/`.
6. Expone Qt de los wheels vía `LD_LIBRARY_PATH` / `QT_PLUGIN_PATH`
   (sin mezclar Qt del sistema). Ver `packaging/linux/AppRun.sh`.

## 5. Reconstruir en Windows (onedir, sin onefile)

En un Windows 10/11 real con Python 3.10+ y PyInstaller:

```bat
pip install -r requirements.txt
pip install pyinstaller
pyinstaller packaging\windows\devhub.spec
```

Salida: `dist\devhub\devhub.exe` (+ `devhub-task.exe`, carpeta onedir).
Verificación pendiente tras compilar: listar `dist\devhub` y confirmar
que no hay `Qt{Charts,Graphs,DataVisualization,VirtualKeyboard,
HttpServer,NetworkAuth,WebEngine,Pdf}*` ni `PySide6\QtCharts*.pyd`,
y que `LICENSE`, `THIRD-PARTY-NOTICES.md`, `licenses\` y `docs\`
quedan junto al `.exe`.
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
  2. Sustituir `squashfs-root/usr/lib/python3.10/site-packages/PySide6/`
     por una compilación compatible (misma versión mayor, ABI manylinux,
     Qt 6.12.x interface-compatible).
  3. Reempaquetar con `appimage-builder` o `appimagetool`.
- Opción B (recombinación):
  usar el código de DevHub (MIT, en el repo y en
  `usr/src/devhub/` del paquete) + este BUILDING.md
  + fuente Qt/PySide6 (§2) para generar un AppImage propio.

Limitación: el usuario necesita herramientas (appimagetool) y una
compilación Qt/PySide6 compatible con glibc 2.35 / Python 3.10.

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
