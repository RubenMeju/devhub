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
    "PySide6.QtSvg",
]

# App principal (GUI, sin consola).
main_analysis = Analysis(
    [str(PROJECT_ROOT / "main.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=[
        (str(PROJECT_ROOT / "assets" / "devhub.svg"), "assets"),
        (str(PROJECT_ROOT / "assets" / "devhub-256.png"), "assets"),
    ],
    hiddenimports=common_hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "unittest", "pytest"],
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

coll = COLLECT(
    main_exe,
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
