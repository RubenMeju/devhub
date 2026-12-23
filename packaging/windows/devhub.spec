# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec de DevHub (Windows 10/11).
Construir en Windows con PyInstaller instalado:
    pip install pyinstaller
    pyinstaller packaging/windows/devhub.spec
Salida: dist/devhub/devhub.exe (+ devhub-task.exe consola).
La versión se lee de core/version.py (única fuente).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(SPECPATH).parent.parent))  # noqa: F821
from core.version import __version__  # noqa: E402

PROJECT_ROOT = Path(SPECPATH).parent.parent  # noqa: F821
ICON = str(PROJECT_ROOT / "assets" / "devhub.ico")

common_hidden = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtNetwork",
    "PySide6.QtSvg",  # QIcon(assets/devhub.svg) necesita el plugin qsvg
    "PySide6.QtMultimedia",  # reproductor integrado (ui/player_widget.py)
    "PySide6.QtMultimediaWidgets",  # QVideoWidget del reproductor integrado
]

# Módulos Qt que DevHub NO usa. Se excluyen para que no entren en el
# bundle onedir: varios son solo-GPL (Charts, Graphs, DataVisualization,
# VirtualKeyboard, HttpServer, NetworkAuth, ...) o innecesarios
# (WebEngine/Pdf = Chromium, 3D, ...). QtMultimedia/QtMultimediaWidgets
# NO se excluyen: los usa el reproductor integrado. Verificación real
# pendiente: tras compilar en Windows, comprobar que dist\devhub no
# contiene Qt{Charts,Graphs,DataVisualization,VirtualKeyboard,HttpServer,
# NetworkAuth,WebEngine,Pdf}* ni PySide6/QtCharts*.pyd. No afirmar la
# exclusión hasta ver ese listado.
excluded_qt = [
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DRender",
    "PySide6.QtBluetooth",
    "PySide6.QtCharts",
    # QtConcurrent NO se excluye: es Essentials/LGPL y Qt puede cargarlo
    # internamente; excluir su binding podría romper el arranque.
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtGraphsWidgets",
    "PySide6.QtHttpServer",
    "PySide6.QtLocation",
    "PySide6.QtNetworkAuth",
    "PySide6.QtNfc",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtPositioning",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQuickControls2",
    "PySide6.QtQuickWidgets",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtSensors",
    "PySide6.QtSerialBus",
    "PySide6.QtSerialPort",
    "PySide6.QtSpatialAudio",
    "PySide6.QtStateMachine",
    "PySide6.QtTextToSpeech",
    "PySide6.QtVirtualKeyboard",
    "PySide6.QtWebChannel",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebSockets",
    "PySide6.QtWebView",
]

# App principal (GUI, sin consola).
main_analysis = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=[
        (str(PROJECT_ROOT / "assets" / "devhub.svg"), "assets"),
        (str(PROJECT_ROOT / "assets" / "devhub-256.png"), "assets"),
        # Iconos SVG monocromos del reproductor (ui/icons.py); si faltan,
        # la UI cae a texto simple. QtSvg viaja en common_hidden (qsvg).
        (str(PROJECT_ROOT / "assets" / "icons"), "assets/icons"),
        # Materiales legales LGPL: junto al .exe (onedir, ficheros separados).
        # docs/BUILDING.md viaja DENTRO del paquete para que
        # THIRD-PARTY-NOTICES.md y el diálogo Acerca de no apunten a un
        # documento ausente.
        (str(PROJECT_ROOT / "LICENSE"), "."),
        (str(PROJECT_ROOT / "THIRD-PARTY-NOTICES.md"), "."),
        (str(PROJECT_ROOT / "docs" / "BUILDING.md"), "docs"),
    ] + [
        # Todas las licencias de terceros versionadas en licenses/*.txt
        # (LGPL/GPL de Qt, BSD/Apache psutil+cryptography, MIT-0 cffi,
        # GPL mutagen, PSF CPython, LGPL-2.1 FFmpeg).
        (str(p), "licenses")
        for p in sorted((PROJECT_ROOT / "licenses").glob("*.txt"))
    ],
    hiddenimports=common_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"] + excluded_qt,
    noarchive=False,
)
main_pyz = PYZ(main_analysis.pure, main_analysis.zipped_data)
main_exe = EXE(
    main_pyz,
    main_analysis.scripts,
    [],
    exclude_binaries=True,
    name="devhub",
    debug=False,
    strip=False,
    upx=True,
    console=False,  # windowed: sin consola
    icon=ICON,
    version=None,
)

# CLI devhub-task (consola).
task_analysis = Analysis(
    [str(PROJECT_ROOT / "bin" / "devhub-task")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest", "PySide6"],
    noarchive=False,
)
task_pyz = PYZ(task_analysis.pure, task_analysis.zipped_data)
task_exe = EXE(
    task_pyz,
    task_analysis.scripts,
    [],
    exclude_binaries=True,
    name="devhub-task",
    debug=False,
    strip=False,
    upx=True,
    console=True,
    icon=ICON,
)

# Los excludes de Analysis retiran los bindings Python, pero los hooks de
# PySide6 de PyInstaller siguen recogiendo las DLLs Qt (Qt6Pdf.dll,
# Qt6VirtualKeyboard.dll, ...) en el bundle. Se filtran aquí con la MISMA
# lista que valida el CI (release.yml: QtCharts/Graphs/DataVisualization/
# VirtualKeyboard/HttpServer/NetworkAuth/WebEngine/Pdf + variantes Qt6).
# Sin esto el paso "Validar binario" falla y no hay artefacto Windows
# (y sin artefacto Windows no hay Release, tampoco el AppImage).
_FORBIDDEN_DLL_STEMS = (
    "QtCharts", "Qt6Charts",
    "QtGraphs", "Qt6Graphs",
    "QtDataVisualization", "Qt6DataVisualization",
    "QtVirtualKeyboard", "Qt6VirtualKeyboard",
    "QtHttpServer", "Qt6HttpServer",
    "QtNetworkAuth", "Qt6NetworkAuth",
    "QtWebEngine", "Qt6WebEngine",
    "QtPdf", "Qt6Pdf",
)
# Higiene extra (insensible a caso): plugin de teclado virtual y plugin
# de imagen PDF, huérfanos una vez retiradas sus DLLs (Qt los omitiría
# con un aviso; se retiran para un bundle sin dependencias rotas).
_EXTRA_FORBIDDEN_SUBSTRINGS = ("virtualkeyboard", "webengine", "qtpdf", "qpdf")


def _without_forbidden_binaries(toc):
    kept = []
    for dest, src, kind in toc:
        name = Path(dest).name
        if any(name.startswith(stem) for stem in _FORBIDDEN_DLL_STEMS):
            continue
        lowered = name.lower()
        if any(sub in lowered for sub in _EXTRA_FORBIDDEN_SUBSTRINGS):
            continue
        kept.append((dest, src, kind))
    return kept


main_analysis.binaries = _without_forbidden_binaries(main_analysis.binaries)

coll = COLLECT(    main_exe,
    main_analysis.binaries,
    main_analysis.zipfiles,
    main_analysis.datas,
    task_exe,
    task_analysis.binaries,
    task_analysis.zipfiles,
    task_analysis.datas,
    strip=False,
    upx=True,
    name="devhub",
)
