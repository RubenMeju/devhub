# Política de seguridad de DevHub

## Reportar una vulnerabilidad

**No abras un issue público** para problemas de seguridad (bóveda,
cifrado, credenciales, ejecución remota, escalada local).

Usa el aviso privado de GitHub (*Private vulnerability reporting*) en
la pestaña **Security** del repositorio
[`RubenMeju/devhub`](https://github.com/RubenMeju/devhub/security/advisories/new),
o escribe al mantenedor por su perfil de GitHub
([RubenMeju](https://github.com/RubenMeju)).

Incluye: versión afectada (`core/version.py` / Acerca de), sistema
operativo, pasos mínimos para reproducir y el impacto estimado.
Recibirás acuse de recibo y el parche se publicará como release con
nota de seguridad.

## Alcance

- Bóveda (`vault.enc`, KDF, permisos, backups), migraciones y filelock.
- Superficie de red (`core/tmdb_client.py`, `core/media_poster_sources.py`,
  `weather_client.py`, `update_check.py`, `netstats.py`) y Docker
  (`core/docker_actions.py`).
- Empaquetado (AppImage, instalador Windows) y dependencias fijadas
  en `requirements.txt`.

## Buenas prácticas para usuarias

- Verifica el SHA256 publicado antes de ejecutar el AppImage.
- Si olvidas la contraseña maestra, el contenido de `vault.enc` es
  irrecuperable por diseño (Fernet + PBKDF2-HMAC-SHA256).
