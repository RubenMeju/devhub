#!/bin/sh
# AppRun de DevHub: ejecuta el entry point dentro del AppDir.
# Los datos personales viven en ~/.config/devhub y ~/.local/share/devhub,
# siempre fuera del AppImage.
HERE="$(dirname "$(readlink -f "$0")")"
SITE="$HERE/usr/lib/python3.12/site-packages"
# Qt empaquetado vía wheels PySide6: anteponer sus libs/plugins y no
# mezclar con el Qt del sistema.
export LD_LIBRARY_PATH="$SITE/PySide6/Qt/lib:$SITE/PySide6:$HERE/usr/lib:${LD_LIBRARY_PATH}"
export QT_PLUGIN_PATH="$SITE/PySide6/Qt/plugins:$HERE/usr/lib/qt6/plugins:${QT_PLUGIN_PATH}"
export QT_QPA_PLATFORM_PLUGIN_PATH="$SITE/PySide6/Qt/plugins/platforms"
export QML2_IMPORT_PATH="$SITE/PySide6/Qt/qml:${QML2_IMPORT_PATH}"
# Sin QT_QPA_PLATFORMTHEME forzado: Qt elige wayland/xcb según la sesión
# (coherente con packaging/linux/AppImageBuilder.yml).
# Python del bundle (3.12 standalone) con su site-packages por delante.
export PYTHONPATH="$SITE:${PYTHONPATH}"
exec "$HERE/usr/bin/python3" "$HERE/usr/src/devhub/main.py" "$@"
