# Desinstalar DevHub sin perder datos

Por defecto la desinstalación **conserva** tus datos personales:

- Configuración (`config.json`).
- Bóveda (`vault.enc`).
- Tareas (`tasks.json`).
- Historial y pósters multimedia.
- Informes de migración y copias.

## Linux Mint (AppImage)

1. Sal de DevHub (*bandeja → Salir completamente*).
2. Borra el archivo `.AppImage`.
3. Opcional: elimina el autostart `~/.config/autostart/devhub.desktop`.
4. Tus datos (`~/.config/devhub`, `~/.local/share/devhub`) **no se tocan**.
   Bórralos a mano solo si quieres eliminarlos definitivamente
   (la bóveda cifrada será ilegible sin tu contraseña maestra).

## Windows (instalador)

1. Sal de DevHub (*bandeja → Salir completamente*).
2. Panel de control → Desinstalar *DevHub*.
3. El desinstalador pregunta si quieres eliminar también los datos
   (`%APPDATA%\DevHub`, `%LOCALAPPDATA%\DevHub`): la casilla viene
   **desmarcada**. Déjala así para conservarlos.
4. La entrada de inicio automático (`HKCU\...\Run\DevHub`) se elimina
   siempre al desinstalar.

## Borrado definitivo (ambos sistemas)

1. Desinstala el programa.
2. Borra las carpetas de datos de la tabla de `docs/INSTALAR.md`.
3. Sin la contraseña maestra, cualquier copia residual de `vault.enc` es
   criptográficamente ilegible (Fernet + PBKDF2-HMAC-SHA256, 600 000
   iteraciones en bóvedas actuales).
