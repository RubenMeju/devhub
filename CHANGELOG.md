# Registro de cambios de DevHub

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.0.0/).
La versión actual vive en `core/version.py`.

## [0.1.0] — vista previa (preview)

Primera publicación:

- AppImage x86_64 basado en Ubuntu 22.04 (glibc 2.35).
- Instalador Windows 10/11 x64 (experimental, empaquetado onedir).

### Añadido

- Monitor del sistema (CPU/RAM/GPU), top de procesos, Docker básico
  (iniciar/parar/reiniciar + logs con confirmación), discos, red local
  + latencia TCP opt-in y meteorología Open-Meteo opt-in.
- Bóveda cifrada (Fernet + PBKDF2-HMAC-SHA256, 390 000 iteraciones),
  bloqueo automático por inactividad, copias verificadas y ACL privada.
- Ocio: biblioteca local de películas y series, reproductor integrado
  (QtMultimedia + FFmpeg del bundle), tarjeta del siguiente capítulo
  con autoplay cancelable, estadísticas locales de visionado.
- Pósters TMDB opt-in (clave cifrada en la bóveda), comprobación de
  versiones contra GitHub Releases (solo aviso, sin descargas).
- Empaquetado Linux AppImage + instalador Windows experimental y
  documentos de instalación, actualización, desinstalación y construcción.

### Estado

- **Windows:** empaquetado e instalador publicados como **experimental**,
  pero **no validados en Windows real**; la compatibilidad no está
  garantizada (ver `docs/VALIDACION-WINDOWS.md`).
- **Wayland:** no validado en sesión real; la app elige el plugin Qt
  según la sesión.

[0.1.0]: https://github.com/RubenMeju/devhub/releases/tag/v0.1.0
