# Avisos de terceros — DevHub

Este documento acompaña a las distribuciones binarias de DevHub
(AppImage Linux, instalador Windows) y al código fuente.

## 1. DevHub

DevHub — Developer Hub (la versión del árbol distribuido es la de
`core/version.py`).

Copyright (c) 2026 RubenMeju.

Licencia: MIT. Ver `LICENSE` en la raíz del proyecto.

La licencia MIT de DevHub cubre únicamente el código propio de DevHub
(`main.py`, `core/`, `ui/`, `bin/`).
No se aplica a las dependencias de terceros listadas abajo, que
conservan sus propias licencias.

### CPython (intérprete redistribuido en el AppImage)

- CPython 3.12.16 — intérprete incluido en el AppImage Linux vía
  `python-build-standalone` (release 20261215, baseline x86_64,
  `install_only_stripped`; SHA256 verificado en la receta). En Windows
  el intérprete lo aporta PyInstaller desde el Python del CI.
  Licencia: PSF License Agreement (Python Software Foundation),
  texto incluido en `licenses/PSF-2.0-CPython.txt` (también en
  https://docs.python.org/3.12/license.html). El código fuente
  está en https://github.com/python/cpython (etiqueta v3.12.16).

## 2. Qt y PySide6 (LGPL-3.0-only, a elección GPL)

Componentes **redistribuidos** (dentro del AppImage / carpeta onedir):

- PySide6_Essentials 6.12.1 — bindings oficiales de Qt ("Qt for Python",
  parte Essentials). Origen binario:
  `pip install PySide6_Essentials==6.12.1` (wheels de PyPI, proyecto Qt).
  Documentación: https://doc.qt.io/qtforpython/
  Repositorio: https://code.qt.io/cgit/pyside/pyside-setup.git/
- Shiboken6 6.12.1 — generador de bindings, parte de Qt for Python.
  Llega como dependencia de PySide6_Essentials, con la misma licencia.
- Qt 6.12.1 — framework C++ subyacente incluido en el wheel de Essentials
  (`PySide6/Qt/lib`, plugins en `PySide6/Qt/plugins`).
  Verificado con `QtCore.qVersion() == "6.12.1"`.

Licencia declarada (METADATA de `pyside6_essentials-6.12.1.dist-info`):

> `License: LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`

DevHub distribuye Qt/PySide6 **bajo LGPL-3.0-only** (opción LGPL,
válida para enlace dinámico sin publicar el código propio).

**No** se distribuyen el metapaquete `PySide6` completo ni
`PySide6_WebEngine` o `PySide6_Pdf`: la receta instala Essentials y
Addons, y este último **solo por QtMultimedia/QtMultimediaWidgets**
(reproductor integrado, LGPL como el resto de Qt). Los demás módulos
de Addons (QtCharts, QtGraphs, QtDataVisualization,
QtVirtualKeyboard, QtHttpServer, QtNetworkAuth, etc.) y los motores
Chromium/PDF (que en la 6.11.3 llegan dentro del propio wheel de
Addons) se podan del bundle (incluidos `QtWebEngineProcess`,
recursos `.pak`, traducciones y qml de WebEngine).
La receta del AppImage falla si detecta esos ficheros tras la poda,
y el spec de Windows los lista en `excludes`.
El wheel de Essentials aún arrastra 4 bibliotecas de módulos
solo-GPL sin bindings (Lottie, WaylandCompositor, QmlCompiler,
QuickTimeline); la receta AppImage las poda con sus plugins
exclusivos tras verificar que DevHub no las usa (ver
`docs/BUILDING.md` §1).

### QtMultimedia y FFmpeg empaquetado

El reproductor integrado usa QtMultimedia con su backend FFmpeg, ambos
distribuidos **bajo LGPL** (Qt bajo LGPL-3.0-only a elección; FFmpeg
compilado por Qt en configuración LGPL, versión 2.1 o posterior según
informa el propio backend en runtime). Las bibliotecas FFmpeg viajan
como ficheros separados dentro del paquete (`PySide6/Qt/lib/libav*`,
`libsw*`), sustituibles como el resto de Qt. El audio del sistema
(PulseAudio/ALSA) NO viaja en el paquete: se usa el del equipo
(`libpulse0`, `libasound2` como dependencias apt del AppImage).

Módulos Qt utilizados por DevHub (todos disponibles bajo LGPL):
QtCore, QtGui, QtWidgets, QtNetwork, QtSvg
(QtSvg es necesario para renderizar el icono `assets/devhub.svg` y los
iconos del reproductor `assets/icons/player/*.svg` vía `ui/icons.py`;
verificado por imports en `main.py`, `core/` y `ui/`) más
QtMultimedia y QtMultimediaWidgets (reproductor integrado).

Iconos del reproductor (`assets/icons/player/`): dibujos originales de
DevHub, estilo geométrico inspirado en el set Lucide (ISC License,
https://lucide.dev, Copyright Lucide Contributors). No se copia ningún
archivo de Lucide; solo la convención visual (trazo 2px, esquinas
redondeadas, rejilla 24px). Sin atribución obligatoria adicional.
DevHub **no** importa ningún módulo solo-GPL.
Si en el futuro se usara alguno, la distribución pasaría a requerir
GPL y este documento deberá actualizarse.

### Obligaciones LGPL que debe cumplir esta distribución

Según https://www.qt.io/development/open-source-lgpl-obligations
(resumen informativo; el texto vinculante es `licenses/LGPL-3.0-only.txt`
y `licenses/GPL-3.0-only.txt`):

1. Aviso prominente de que se usa la biblioteca LGPL (este fichero
   y el diálogo "Acerca de" en la app).
2. Copia íntegra de LGPL-3.0 y GPL-3.0 junto al programa
   (`licenses/` dentro del paquete y del repositorio).
3. Acceso al código fuente correspondiente de la biblioteca usada
   (incluso sin modificaciones): ver `docs/BUILDING.md` para
   versiones exactas y fuentes oficiales.
4. Posibilidad de sustituir / volver a enlazar la biblioteca por el
   usuario (enlace dinámico, bibliotecas como ficheros separados):
   ver `docs/BUILDING.md`, secciones AppImage y Windows onedir.
   **Pendiente de validación experimental**: el procedimiento está
   documentado pero aún no se ha probado la sustitución en un
   AppImage extraído ni en un Windows real. No se afirma el
   cumplimiento de LGPL §4(d)(1) hasta entonces.
5. Sin restricciones adicionales a los derechos LGPL; sin tivoización.
6. Si no se puede cumplir todo, no distribuir.

### Código fuente correspondiente

- PySide6/Shiboken6 6.12.1: https://code.qt.io/cgit/pyside/pyside-setup.git/
  (etiqueta correspondiente a 6.12.1) y https://pypi.org/project/PySide6-Essentials/6.12.1/
- Qt 6.12.1: https://code.qt.io/cgit/qt/qt5.git/ (supermódulo) y
  https://download.qt.io/official_releases/qt/6.11/
- Instrucciones de reconstrucción y sustitución: `docs/BUILDING.md`
  (**incluido dentro de cada paquete**, ver §7).

## 3. psutil (BSD-3-Clause, redistribuida)

- psutil 7.2.2 — monitorización de sistema y procesos.
  Autor: Giampaolo Rodola y colaboradores.
  Copyright (c) 2009, Jay Loden, Dave Daeschler, Giampaolo Rodola.
  Licencia: BSD-3-Clause (texto en `licenses/BSD-3-Clause-psutil.txt`).
  Origen binario: `pip install psutil==7.2.2`.
  Origen fuente: https://github.com/giampaolo/psutil
  PyPI: https://pypi.org/project/psutil/

Requiere conservar el aviso de copyright y la renuncia de garantía
en la documentación del binario (este fichero cumple ese requisito).

## 4. cryptography (Apache-2.0 OR BSD-3-Clause, redistribuida)

- cryptography 51.0.1 — primitivas criptográficas (Fernet para la bóveda).
  Autor: The Python Cryptographic Authority and individual contributors.
  Licencia: Apache-2.0 OR BSD-3-Clause (a elección).
  Origen binario: `pip install cryptography==51.0.1`.
  Origen fuente: https://github.com/pyca/cryptography
  PyPI: https://pypi.org/project/cryptography/
  Textos: incluidos en este repositorio/paquete como
  `licenses/Apache-2.0-cryptography.txt` y
  `licenses/BSD-3-Clause-cryptography.txt` (copias de los `LICENSE.*`
  del wheel; orígenes en https://github.com/pyca/cryptography).

## 4.1. mutagen (GPL-2.0-or-later, redistribuida)

- mutagen 1.47.0 — lectura/escritura de metadatos de audio (ID3, Vorbis,
  MP4, ASF) para la biblioteca musical (artista/álbum/año/duración y
  portada embebida). Pura Python, sin dependencias.
  Autor: The Mutagen contributors.
  Licencia: GPL-2.0-or-later según el `License` de su METADATA de
  PyPI (corrección 2026-12-23: antes constaba como Expat/MIT por
  error). Texto completo en `licenses/GPL-2.0-or-later-mutagen.txt`;
  código fuente: https://github.com/quodlibet/mutagen
  Origen binario: `pip install mutagen==1.47.0`.
  PyPI: https://pypi.org/project/mutagen/

  Nota de distribución: DevHub se publica bajo MIT (compatible con
  GPL-2.0-or-later). Al distribuir binarios que incluyen mutagen
  (AppImage / instalador Windows), la copia combinada debe cumplir la
  GPL-2.0-or-later para mutagen: se incluye el texto completo de la
  licencia (`licenses/GPL-2.0-or-later-mutagen.txt`), este aviso y la
  oferta de código fuente correspondiente (el de mutagen en
  https://github.com/quodlibet/mutagen y el de DevHub en su repositorio
  público). Si no se desea esa obligación, mutagen puede retirarse del
  bundle: el escáner musical degrada sin él (es opcional en runtime).

## 5. Dependencias transitivas incluidas en los paquetes

Proceden de los wheels de `cryptography` / `cffi` y se distribuyen
porque `pip install -r requirements.txt` (fijado) las incluye:

- cffi 2.1.1 — interfaz C para Python. Licencia: MIT-0 (texto en
  `licenses/MIT-0-cffi.txt`). Origen: https://github.com/python-cffi/cffi
- pycparser 3.12 — analizador C usado por cffi.
  Licencia: BSD-3-Clause (texto en `licenses/BSD-3-Clause-pycparser.txt`).
  Origen: https://github.com/eliben/pycparser
  (hasta dic-2026 fijado en 3.11 por el antiguo bundle Python 3.10;
  alineado con desarrollo tras el corte a CPython 3.12).

## 6. Dependencias SOLO de desarrollo (NO redistribuidas)

No entran en el AppImage ni en la carpeta onedir de Windows:

- Python 3.12 (desarrollo; el del bundle AppImage se redistribuye vía
  standalone, ver §1 CPython).
- `pip`, `venv` (instalación de dependencias).
- PyInstaller (construcción Windows, `pip install pyinstaller`).
- appimage-builder / appimagetool (construcción AppImage).
- Inno Setup 6 (instalador Windows).
- pytest / unittest (batería `tests/`, ~1.056 métodos de test; excluidos del spec).
- tkinter (excluido del spec).

## 7. TMDB (sin licencia de código; atribución de datos)

Los pósters y metadatos de películas/series se descargan opcionalmente
desde The Movie Database (TMDB), solo si el usuario activa la opción
y aporta su propia API key.

> Este producto utiliza la API de TMDB pero no está respaldado
> ni certificado por TMDB. Los pósters y metadatos pertenecen a
> sus respectivos propietarios.

Ver https://www.themoviedb.org/ y sección "Configuración de TMDB"
en `README.md`.

## 8. Dónde encontrar estos textos en los paquetes

- AppImage: `usr/src/devhub/licenses/` (LGPL-3.0-only.txt,
  GPL-3.0-only.txt), `usr/src/devhub/THIRD-PARTY-NOTICES.md`,
  `usr/src/devhub/LICENSE`, `usr/src/devhub/docs/BUILDING.md`,
  y copia en `usr/share/doc/devhub/` para acceso directo del usuario
  (LICENSE, THIRD-PARTY-NOTICES.md, BUILDING.md, licencias).
- Windows (PyInstaller onedir + Inno Setup): carpeta de instalación,
  `LICENSE` y `THIRD-PARTY-NOTICES.md` junto al ejecutable,
  subcarpetas `licenses\` (LGPL/GPL) y `docs\` (BUILDING.md).
- En la app: diálogo "Acerca de" (bandeja → "Acerca de DevHub")
  con versión, licencia MIT, aviso LGPL y ruta a estos ficheros
  (resuelve la carpeta del .exe en Windows congelado).

## 9. Fuentes consultadas

- https://www.qt.io/development/open-source-lgpl-obligations
- https://doc.qt.io/qtforpython/ (licencia LGPLv3/GPLv3 + comercial)
- https://pypi.org/project/PySide6-Essentials/6.12.1/ (licencia declarada)
- https://www.gnu.org/licenses/lgpl-3.0.html / gpl-3.0.html
  (textos en `licenses/`, descargados de https://www.gnu.org/licenses/)
- METADATA local de `pyside6_essentials-6.12.1`, `psutil-7.2.2`, `cryptography-51.0.1`
  (entorno de validación 6.12.1)

Nota: este documento es informativo y no constituye asesoramiento
legal. Ante cualquier duda sobre la idoneidad de LGPL para un uso
concreto, consultar asesoría legal independiente o valorar la
licencia comercial de Qt.
