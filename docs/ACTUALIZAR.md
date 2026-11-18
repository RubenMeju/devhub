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

## Comprobación automática (solo aviso)

DevHub puede consultar GitHub Releases (`RubenMeju/devhub`) y avisarte si
hay una versión nueva. Es **exclusivamente informativo**
(`core/update_check.py`):

- No descarga nada.
- No ejecuta instaladores.
- No modifica archivos.

## Actualizar en Linux (AppImage)

1. Haz copia de `~/.local/share/devhub/` y `~/.config/devhub/`.
2. Descarga el nuevo AppImage y hazlo ejecutable.
3. Borra o archiva el AppImage antiguo. No hay migración: los datos se
   reutilizan tal cual.

> Aviso LGPL: actualizar sustituye el paquete completo. Si habías
> sustituido manualmente las bibliotecas Qt/PySide6 por una
> compilación propia (ver `docs/BUILDING.md` §6), esa sustitución se
> pierde al reemplazar el AppImage: repite la sustitución sobre el
> paquete nuevo. Los datos personales no se ven afectados.

## Actualizar en Windows (instalador)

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
