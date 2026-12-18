# Actualizar DevHub sin perder datos

## Principios (válidos para Linux y Windows)

1. **Los datos personales nunca se tocan**: el instalador nuevo solo
   sustituye archivos del programa.
2. **Copia de seguridad antes**: exporta o copia tu carpeta de datos
   (tabla de rutas en `docs/INSTALAR.md`) antes de actualizar.
3. **Verificación**: compara que `vault.enc` y `tasks.json` siguen
   existiendo y con el mismo tamaño tras actualizar.
4. **Recuperación**: si algo falla, desinstala el programa (los datos se
   conservan) y reinstala la versión anterior; tus datos siguen ahí.

## Comprobación automática + auto-update 1-clic (Linux)

DevHub consulta GitHub Releases (`RubenMeju/devhub`) y avisa si hay
versión estable nueva
(`core/update_check.py` + `core/update_worker.py` + `ui/update_dialog.py` +
`core/updater.py`):

- Solo considera releases **estables** (ignora borradores y preliminares).
- La comprobación corre en segundo plano sin bloquear el arranque ni la
  bóveda; sin conexión no muestra ningún error al arrancar.
- Cachea la última comprobación (24 h por defecto) y no repite el aviso
  de una versión ya vista u omitida.

En Linux AppImage el diálogo ofrece **Actualizar ahora**: descarga el
`.AppImage` a `~/.local/share/devhub/updates/` (con tope de tamaño de
512 MiB y deadline total de 10 min), verifica su SHA256 contra el
`SHA256.txt` publicado **y** su firma detached Ed25519
(`<AppImage>.sig`, sobre el digest SHA256) contra la clave pública
fijada en `core/updater.py`, sustituye el AppImage en ejecución
(guardando `.bak` del anterior; si la copia `.bak` falla, aborta) y
propone reiniciar. Sin SHA256 o sin firma válida se aborta y se indica
el motivo: nunca se ejecuta nada sin hash y firma válidos
(fail-closed), y solo se descarga por HTTPS desde hosts de GitHub. La
clave privada de firma vive únicamente como secret de GitHub Actions
(`DEVHUB_UPDATE_PRIVATE_KEY_B64`, base64 de los 32 bytes crudos Ed25519)
durante la publicación manual; rota la clave una vez al año o ante
sospecha de compromiso (la nueva pública hay que publicarla en una
release posterior firmada con la antigua o asumir descarga manual).

> **Nota:** las releases anteriores a la introducción de la firma no
> publican `.sig`; un DevHub con verificador de firma no se
> auto-actualizará desde ellas (cae al flujo manual), por diseño.

En Windows (y si el AppImage no es escribible) se mantiene el flujo
manual: abrir la Release en el navegador e instalar a mano.

Cuando hay novedad verás un diálogo con versión instalada y nueva, fecha
de publicación y resumen de novedades, y acciones:

- **Actualizar ahora** (Linux AppImage escribible): 1-clic con
  progreso + verificación SHA256 + firma Ed25519 + reinicio opcional.
- **Descargar actualización** (Windows o AppImage no escribible): abre
  en tu navegador la URL oficial del asset. Si la Release no publica
  asset para tu plataforma, abre la página general de la Release.
- **Ver novedades**: abre la página de la Release.
- **Omitir esta versión**: no volver a avisar de esa versión.
- **Cerrar**: posponer el aviso (no vuelve a aparecer en la sesión).

En flujo manual, si la Release publica un SHA256 verifícalo con
`sha256sum` (Linux) o `Get-FileHash` (Windows) tras descargar. El
auto-update 1-clic además exige la firma Ed25519 descrita arriba; un
SHA256 coincidente por sí solo no basta para instalar automáticamente.

Comprobación manual: bandeja → *Buscar actualizaciones…* o
*Acerca de DevHub* → *Buscar actualizaciones*. El resultado siempre se
muestra (incluido «ya tienes la última versión» o el motivo del fallo).

## Actualizar en Linux (AppImage)

Recomendado: **Actualizar ahora** desde el diálogo (no tocas GitHub).
Hace copia `.bak` del AppImage anterior junto al actual por si quieres
volver atrás. Tus datos se reutilizan tal cual.

Manual alternativo:

1. Haz copia de `~/.local/share/devhub/` y `~/.config/devhub/`.
2. Descarga el nuevo AppImage y hazlo ejecutable.
3. Borra o archiva el AppImage antiguo. No hay migración: los datos se
   reutilizan tal cual.

> Aviso LGPL: actualizar sustituye el paquete completo. Si habías
> sustituido manualmente las bibliotecas Qt/PySide6 por una
> compilación propia (ver `docs/BUILDING.md` §6), esa sustitución se
> pierde al reemplazar el AppImage: repite la sustitución sobre el
> paquete nuevo. Los datos personales no se ven afectados.

## Actualizar en Windows (instalador experimental)

> **Aviso:** el instalador Windows es experimental y aún no está validado
> en Windows real. La actualización no ha sido probada de extremo a
> extremo en ese sistema.

1. Haz copia de `%APPDATA%\DevHub` y `%LOCALAPPDATA%\DevHub`.
2. Ejecuta el nuevo `DevHub-Setup-<versión>.exe` (misma carpeta).
3. Tus datos y el inicio automático se conservan.

> Aviso LGPL: el instalador sobrescribe la carpeta del programa con
> `ignoreversion recursesubdirs`. Si habías sustituido manualmente
> las DLL de Qt/PySide6 por una compilación propia (ver
> `docs/BUILDING.md` §6.2), guarda copia de esas DLL antes de
> actualizar y vuelve a colocarlas después. Los datos personales
> no se ven afectados.

## Si la migración entre rutas antiguas/nuevas se activa (Windows)

- La app **copia, nunca mueve**: el origen queda intacto.
- Verifica cada copia con **SHA256** antes de usarla.
- Si un archivo difiere en destino, **conserva ambos**
  (`<nombre>.migrated-from-legacy`).
- Si hay **dos `vault.enc` diferentes, se detiene** y pide tu decisión:
  nunca sobrescribe ni duplica bóvedas.
- Genera `migration_report*.json` y `migration_backup/` en datos nuevos.
