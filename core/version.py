"""Única fuente de la versión de DevHub.

La leen: la app (título/acerca de), ``update_check`` (comparación con
GitHub Releases) y los scripts de empaquetado (AppImage, PyInstaller,
Inno Setup). No duplicar el número en ningún otro fichero.
"""

from __future__ import annotations

__version__ = "0.1.0"
APP_SLUG = "devhub"
GITHUB_REPO = "RubenMeju/devhub"
