#!/bin/sh
# Lanzador dentro del AppDir: `devhub`, `devhub-task`, `devhub-notify`.
HERE="$(dirname "$(readlink -f "$0")")/../.."
SRC="$HERE/usr/src/devhub"
PYTHON="$HERE/usr/bin/python3"
SITE="$HERE/usr/lib/python3.12/site-packages"
export LD_LIBRARY_PATH="$SITE/PySide6/Qt/lib:$SITE/PySide6:$HERE/usr/lib:${LD_LIBRARY_PATH}"
export QT_PLUGIN_PATH="$SITE/PySide6/Qt/plugins:$HERE/usr/lib/qt6/plugins:${QT_PLUGIN_PATH}"
export QT_QPA_PLATFORM_PLUGIN_PATH="$SITE/PySide6/Qt/plugins/platforms"
export QML2_IMPORT_PATH="$SITE/PySide6/Qt/qml:${QML2_IMPORT_PATH}"
export PYTHONPATH="$SITE:${PYTHONPATH}"
case "$(basename "$0")" in
  devhub-task) exec "$PYTHON" "$SRC/bin/devhub-task" "$@" ;;
  devhub-notify) exec "$PYTHON" "$SRC/bin/devhub-notify" "$@" ;;
  *) exec "$PYTHON" "$SRC/main.py" "$@" ;;
esac
