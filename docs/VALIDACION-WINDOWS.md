# Protocolo de validación en Windows real

> **Windows 10/11: empaquetado y adaptación preliminar implementados,
> pero no probados ni validados en Windows real. La compatibilidad no
> está garantizada.** Este documento es solo el guion; el resultado debe
> registrarse a mano. No ejecutar instaladores fuera de un Windows real.
> No afirmar que el instalador, la bandeja, el autostart, la instancia
> única o las ACL NTFS funcionan hasta completar este protocolo.

El instalador se publica desde la v0.1.0 (versión actual: 0.6.1) como
**experimental**, pero este protocolo de validación sigue pendiente.

## Pre-validación estática y en CI (2026-12-21)

Auditoría de código punto por punto + evidencia de CI (`windows-2025`,
suite rápida y lenta en verde, build de onedir e instalador Inno en
cada push). Reduce lo manual pendiente, pero **no sustituye** los
puntos interactivos de abajo (bandeja real, login con autostart,
desinstalación, sustitución de DLL):

| Punto | Evidencia estática / CI | Pendiente manual |
|---|---|---|
| 1. Instalación | `installer.iss`: `PrivilegesRequired=lowest`, tareas sin marcar por defecto, `{autopf}` por usuario, onedir para LGPL; CI compila el instalador en cada push | Flujo interactivo del asistente |
| 2. Arranque y pestañas | Suite rápida Windows construye las 4 pestañas y la bóveda (offscreen) en CI | Pintado/HID en escritorio real |
| 3. Bandeja | `QSystemTrayIcon` estándar (Qt) | Clic/menu/hint interactivos |
| 4. Autostart | Instalador (HKCU `Run`, ruta entrecomillada, `uninsdeletevalue`) y `core/autostart.py` (winreg, mismo formato `"<exe>" --minimized`) | Reinicio de sesión real |
| 5. ACL NTFS | `core/platform_utils._secure_file_windows_acl`: SID del token del proceso, `EXPLICIT_ACCESS` tipada, DACL protegida solo-usuario vía `SetNamedSecurityInfoW`; ejercida por los tests de bóveda en el runner Windows | Verificar con `icacls` que otros usuarios quedan denegados |
| 6. File locking | `msvcrt.locking` (1 byte) en `core/filelock.py`; instancia única por `QLocalServer` (named pipe en Windows); tests multiproceso en CI Windows | Doble instancia interactiva |
| 7. Migración | Copia sin sobrescritura (`os.link`) en `core/migration.py`, tests en CI | Escenario con datos ficticios a mano |
| 8. Desinstalación | `CurUninstallStepChanged`: pregunta con `MB_DEFBUTTON2` (No por defecto); nunca borra si no se marca Sí | Desinstalar/reinstalar real |
| 9. Sustitución Qt (LGPL) | onedir con DLLs separadas (sin onefile) | Sustituir una DLL y rearrancar |
| `publish` (Release) | Inputs de download-artifact v8 y action-gh-release v3 verificados contra su `action.yml`; CI no lo ejerce (solo dispatch con tag) | Primer dispatch real con tag (publica la Release directamente, sin borrador) |

Requisitos del equipo de prueba: Windows 10 1809+ / 11 x64,
usuario estándar (sin administrador), Python 3.12+ solo si se
reconstruye desde fuente.

## 1. Instalación

1. Descargar `DevHub-Setup-<versión>.exe` (Release).
2. Ejecutar sin administrador. Comprobar carpeta por usuario
   (`{autopf}` / `%LOCALAPPDATA%\Programs\DevHub` según Inno).
3. Marcar y desmarcar "acceso directo en escritorio".
4. Marcar y desmarcar "Iniciar DevHub con Windows (HKCU Run)".
5. Finalizar con y sin "Iniciar DevHub ahora".

Esperado: instalación sin UAC, iconos según opciones,
clave `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\DevHub`
solo si se marcó autostart.

## 2. Arranque y cuatro pestañas

1. Arrancar `devhub.exe`.
2. Comprobar Dashboard (CPU/RAM, top procesos; GPU puede ser N/A).
3. Comprobar Tareas (crear/marcar/historial).
4. Comprobar Bóveda (crear maestra ficticia, añadir entrada,
   bloquear/desbloquear). Usar SOLO datos ficticios.
5. Comprobar Ocio (escanear carpeta ficticia, pósters sin TMDB).

Esperado: las cuatro pestañas abren sin trazas; ningún dato personal
real.

## 3. Bandeja del sistema

1. Cerrar ventana → debe minimizar a bandeja (hint una vez).
2. Menú bandeja: Mostrar/Ocultar, "Iniciar con el sistema",
   "Minimizar a la bandeja al cerrar", "Acerca de DevHub",
   "Salir completamente".
3. "Acerca de" muestra: la versión vigente de `core/version.py`,
   licencia MIT, aviso LGPL Qt,
   y ruta a `licenses\` + `THIRD-PARTY-NOTICES.md`.
4. "Salir completamente" termina el proceso (Task Manager sin devhub).

## 4. Inicio automático

1. Activar en bandeja. Comprobar clave Run con comillas
   (`"<ruta>" --minimized`).
2. Reiniciar sesión: DevHub arranca minimizado a bandeja.
3. Desactivar y comprobar que la clave desaparece.

## 5. Bóveda: ACL NTFS

1. Con bóveda ficticia creada, comprobar ACL de
   `%LOCALAPPDATA%\DevHub\vault.enc`: solo el usuario actual
   (sin lectura para otros usuarios locales).
2. Si la app muestra advertencia de permisos, registrarla.

## 6. File locking multiproceso

1. Abrir dos instancias de `devhub.exe` → la segunda debe salir
   sin ventana (instancia única, mensaje "show" a la primera).
2. Ejecutar `devhub-task.exe` concurrente con la GUI y comprobar
   que `tasks.json` no se corrompe.

## 7. Migración con datos ficticios

1. Preparar `%APPDATA%\DevHub` / `%LOCALAPPDATA%\DevHub` con
   restos antiguos ficticios si aplica.
2. Arrancar y comprobar que `core/migration.py` solo copia,
   nunca mueve/sobrescribe, y ante dos `vault.enc` distintas
   se detiene y pide decisión.

## 8. Instalación / desinstalación / persistencia

1. Desinstalar sin marcar "Eliminar mis datos" → comprobar que
   `%APPDATA%\DevHub` y `%LOCALAPPDATA%\DevHub` se conservan.
2. Reinstalar → los datos ficticios siguen accesibles.
3. Desinstalar marcando "Eliminar mis datos" → comprobar borrado
   solo entonces.

## 9. Sustitución de bibliotecas Qt (LGPL)

1. Cerrar DevHub por completo.
2. Copia de seguridad de la carpeta de instalación.
3. Sustituir DLL de `PySide6` por compilación compatible
   (misma versión Python/MSVC) y rearrancar.
4. Registrar si arranca o falla, y versión sustituida.

> No dar por cumplido el requisito LGPL 4(d) hasta completar
> este punto con éxito al menos una vez.

## 10. Registro

Anotar: versión DevHub, hash del instalador, edición de Windows,
resultados por punto (OK/FAIL + observaciones). No subir
instaladores ni datos personales al repo.
