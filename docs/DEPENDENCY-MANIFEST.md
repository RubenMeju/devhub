# Manifiesto de dependencias — DevHub 0.4.0

Generado: 2026-11-18 (Fase 6). Fuente de verdad de versiones:
`requirements.txt` (pins `==`). Sin descargas para este documento:
los hashes marcados "copia local" se calcularon sobre ruedas halladas
en la caché pip del equipo de construcción (`~/.cache/pip/http-v2`,
artefactos de construcciones previas) y se cotejaron contra los
hashes oficiales de PyPI (solo metadatos JSON, sin descargar ruedas).

**Limitaciones:**
- `hash no disponible localmente` = la rueda exacta no estaba en la
  caché; se indica el nombre oficial y su hash PyPI como referencia
  NO verificada localmente. No se calculó ningún hash sobre archivos
  distintos (los ficheros instalados en `venv/` NO equivalen a la rueda).
- El hash del AppImage NO es el hash de las ruedas.
- Registro de hashes de cada reconstrucción, pendiente como rutina
  (ver `docs/BUILDING.md` §2).

## Distribución Linux (AppImage: CPython 3.12.16 standalone sobre base Jammy)

| Paquete | Versión | Licencia (evidencia METADATA) | Origen oficial | Tipo | Python | Rueda x86_64 usada | SHA256 |
|---|---|---|---|---|---|---|---|
| PySide6_Essentials | 6.12.1 | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` (METADATA local + PyPI) | https://pypi.org/project/PySide6-Essentials/6.12.1/ | directa | <3.16,>=3.10 | `pyside6_essentials-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl` | descarga PyPI ✓ `a00502f8690532b30eb5a40fc2b9268cb43448c668030812f29b542c09f5cec2` |
| PySide6_Addons | 6.12.1 | idem (METADATA local + PyPI) | https://pypi.org/project/PySide6-Addons/6.12.1/ (solo por QtMultimedia/QtMultimediaWidgets; resto podado, ver `docs/BUILDING.md` §1) | directa | <3.16,>=3.10 | `pyside6_addons-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl` | descarga PyPI ✓ `c6a0f5f9a0b20ee3e90f0213ad91502d42d7537e462aa4f60b5ea4cd0c71acd3` |
| shiboken6 | 6.12.1 | idem (METADATA local + PyPI) | https://pypi.org/project/shiboken6/6.12.1/ (dependencia de Essentials) | transitiva (pin explícito) | <3.16,>=3.10 | `shiboken6-6.12.1-cp310-abi3-manylinux_2_34_x86_64.whl` | descarga PyPI ✓ `d03e14ac31e1c14929ac3962120000165a14d87ffef518c6b06457786c1b6f03` |
| Qt | 6.12.1 | idem (elegido LGPL-3.0-only) | dentro del wheel de Essentials; fuentes en `docs/BUILDING.md` §2 | incluida | — | (`QtCore.qVersion()==6.12.1` en bundle) | n/a (parte de Essentials) |
| psutil | 7.2.2 | `BSD-3-Clause` (METADATA local) | https://pypi.org/project/psutil/7.2.2/ | directa | >=3.6 | `psutil-7.2.2-cp36-abi3-manylinux2010_x86_64.manylinux_2_12_x86_64.manylinux_2_28_x86_64.whl` | copia local ✓ `076a2d2f923fd4821644f5ba89f059523da90dc9014e85f8e45a5774ca5bc6f9` |
| cryptography | 51.0.1 | `Apache-2.0 OR BSD-3-Clause` (License-Expression local) | https://pypi.org/project/cryptography/51.0.1/ | directa | >=3.9 (!=3.9.0/3.9.1) | `cryptography-51.0.1-cp39-abi3-manylinux_2_34_x86_64.whl` (abi3: la misma rueda sirve en cp312) | hash oficial `0555f595f0c11827b2560d7f426cb8e7f149647fea4c51c459145864aca46d4c`; **copia local exacta no disponible** (caché con variantes oficiales distintas: `cp311-abi3-manylinux_2_34` y `cp39-abi3-manylinux_2_28`) |
| cffi | 2.1.1 | `MIT-0` (License-Expression local) | https://pypi.org/project/cffi/2.1.1/ (transitiva de cryptography) | transitiva | >=3.10 | `cffi-2.1.1-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` (bundle cp312 desde F4; antes cp310) | descarga PyPI ✓ `c1453022f490d2459a11819d83ad1d586e9ff65a12ac3e705ffebd46d3685dcf` |
| CPython (intérprete del bundle, solo AppImage) | 3.12.16 | `PSF-2.0` | https://github.com/astral-sh/python-build-standalone/releases/tag/20261215 | directa (standalone) | — | `cpython-3.12.16+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz` | descarga GitHub ✓ `482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad` |
| pycparser | 3.11 | `BSD-3-Clause` (License-Expression de la rueda) | https://pypi.org/project/pycparser/3.11/ (transitiva de cffi) | transitiva | >=3.10 | `pycparser-3.11-py3-none-any.whl` (pura Python, sin plataforma) | copia local ✓ `51d5a8ba2be0bbe440b99d2112604c95bbbc3c2748a64260186c541e1729cd80` |
| mutagen | 1.47.0 | `GPL-2.0-or-later` (License de METADATA; añadido 2026-12-23) | https://pypi.org/project/mutagen/1.47.0/ (tags musicales; opcional en runtime) | directa | >=3.8 | `mutagen-1.47.0-py3-none-any.whl` | descarga PyPI ✓ `edd96f50c5907a9539d8e5bba7243d13392a79a4f70aca719` |

Notas:
- La distribución fija `pycparser==3.11` (no 3.12) por inercia verificada:
  el pin venía impuesto por el antiguo bundle Python 3.10 y se mantiene
  tras el corte cp312 (pura Python, validada en el spike F4 bajo 3.12).
  El venv de desarrollo (Python 3.12) lleva 3.12.
- Las ruedas Qt 6.12.1 son `manylinux_2_34` abi3 (la receta incluye esa
  plataforma; Jammy = glibc 2.35, compatible; el mismo fichero abi3
  sirve en cp312). Hashes SHA256 verificados el 2026-11-21 por descarga
  directa de PyPI (`pip download --python-version 3.12 --abi cp312
  --platform manylinux_2_34_x86_64` selecciona las mismas abi3).
- FASE FINAL (2026-11-21; pin a 6.12.1 el 2026-12-21 tras PoC): PySide6 fijado primero en 6.11.3 (la 6.12.0 pierde
  refcount de `True` por emisión Qt→Python y por `disconnect(callable)`
  con SIGABRT en CPython 3.10; la 6.11.3 superó 10.000 emisiones).

## Entorno de desarrollo (NO redistribuido)

Python 3.12 (`requires-python>=3.12` desde el corte F4), venv
sincronizado con los pins de distribución (trío PySide6 6.12.1 verificado
por `scripts/check_env_sync.py`) + psutil 7.2.2/
cryptography 51.0.1/cffi 2.1.1/**pycparser 3.12** (dev) y pilotos
hypothesis 6.131.0 / mutmut 3.10.0. Herramientas: pip,
PyInstaller, appimage-builder, appimagetool, Inno Setup 6,
pytest/unittest. Nada de esto entra en los paquetes (salvo el CPython
standalone del bundle, listado arriba).

## Windows experimental (se construye en CI; NO validado)

Mismo `requirements.txt` (Essentials 6.12.1 + pins idénticos) vía
`pip install` nativo en Windows + `pyinstaller packaging/windows/devhub.spec`.
Las ruedas Windows son variantes `win_amd64` de los mismos proyectos
y versiones; los hashes del instalador se publican junto a cada Release.
**Windows 10/11 no está probado ni validado en hardware real; la
compatibilidad no está garantizada.**
