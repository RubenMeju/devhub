# Manifiesto de dependencias — DevHub 0.1.0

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

## Distribución Linux (AppImage, Python 3.10 Jammy)

| Paquete | Versión | Licencia (evidencia METADATA) | Origen oficial | Tipo | Python | Rueda x86_64 usada | SHA256 |
|---|---|---|---|---|---|---|---|
| PySide6_Essentials | 6.12.0 | `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only` (METADATA local + PyPI) | https://pypi.org/project/PySide6-Essentials/6.12.0/ | directa | <3.16,>=3.10 | `pyside6_essentials-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` | copia local ✓ `16f4b5e41daf49235ae048458243da9efe5f3d8040f9cc5aa454ce69893d3bd9` |
| PySide6_Addons | 6.12.0 | idem (METADATA local + PyPI) | https://pypi.org/project/PySide6-Addons/6.12.0/ (solo por QtMultimedia/QtMultimediaWidgets; resto podado, ver `docs/BUILDING.md` §1) | directa | <3.16,>=3.10 | `pyside6_addons-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` | descarga PyPI ✓ `4ab38c0017f0453671a9313d3a53ca1c0e378924f54b07e596bcea94a9642391` |
| shiboken6 | 6.12.0 | idem (METADATA local + PyPI) | https://pypi.org/project/shiboken6/6.12.0/ (dependencia de Essentials) | transitiva (pin explícito) | <3.16,>=3.10 | `shiboken6-6.12.0-cp310-abi3-manylinux_2_34_x86_64.whl` | copia local ✓ `3bde565bb0890044b5c7f63808adddede5abc241e9395a2bfed61919884d6240` |
| Qt | 6.12.0 | idem (elegido LGPL-3.0-only) | dentro del wheel de Essentials; fuentes en `docs/BUILDING.md` §2 | incluida | — | (`QtCore.qVersion()==6.12.0` en bundle) | n/a (parte de Essentials) |
| psutil | 7.2.2 | `BSD-3-Clause` (METADATA local) | https://pypi.org/project/psutil/7.2.2/ | directa | >=3.6 | `psutil-7.2.2-cp36-abi3-manylinux2010_x86_64.manylinux_2_12_x86_64.manylinux_2_28_x86_64.whl` | copia local ✓ `076a2d2f923fd4821644f5ba89f059523da90dc9014e85f8e45a5774ca5bc6f9` |
| cryptography | 50.0.2 | `Apache-2.0 OR BSD-3-Clause` (License-Expression local) | https://pypi.org/project/cryptography/50.0.2/ | directa | >=3.9 (!=3.9.0/3.9.1) | `cryptography-50.0.2-cp39-abi3-manylinux_2_34_x86_64.whl` (selección según registro de construcción Fase 2) | hash oficial `1981f1db4630889b9ef7803fadef12b056f428cb6b85c27ba57b774793b6093c`; **copia local exacta no disponible** (caché con variantes oficiales distintas: `cp311-abi3-manylinux_2_34` y `cp39-abi3-manylinux_2_28`) |
| cffi | 2.1.1 | `MIT-0` (License-Expression local) | https://pypi.org/project/cffi/2.1.1/ (transitiva de cryptography) | transitiva | >=3.10 | `cffi-2.1.1-cp310-cp310-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` | copia local ✓ `194cffa889098ced9976c3fc6340305e43f6303657d298da55366907c05c22d6` |
| pycparser | 3.11 | `BSD-3-Clause` (License-Expression de la rueda) | https://pypi.org/project/pycparser/3.11/ (transitiva de cffi) | transitiva | >=3.10 | `pycparser-3.11-py3-none-any.whl` (pura Python, sin plataforma) | copia local ✓ `51d5a8ba2be0bbe440b99d2112604c95bbbc3c2748a64260186c541e1729cd80` |

Notas:
- La distribución fija `pycparser==3.11` (no 3.12) porque el bundle usa
  Python 3.10 y `pycparser>=3.12` exige Python >=3.11. El venv de
  desarrollo (Python 3.12) lleva 3.12.
- Las ruedas Qt 6.12 son `manylinux_2_34` (la receta incluye esa
  plataforma; Jammy = glibc 2.35, compatible).

## Entorno de desarrollo (NO redistribuido)

Python 3.12, `venv` con PySide6 6.12.0/Qt 6.12.0/psutil 7.2.2/
cryptography 50.0.2/cffi 2.1.1/**pycparser 3.12**, más el metapaquete
`PySide6` completo (Essentials+Addons+WebEngine+Pdf, 6.12.0) solo para
desarrollo. Herramientas: pip, PyInstaller, appimage-builder,
appimagetool, Inno Setup 6, pytest/unittest. Nada de esto entra en
los paquetes.

## Windows previsto (NO validado, sin construir)

Mismo `requirements.txt` (Essentials 6.12.0 + pins idénticos) vía
`pip install` nativo en Windows + `pyinstaller packaging/windows/devhub.spec`.
Las ruedas Windows son variantes `win_amd64` de los mismos proyectos
y versiones; sus hashes deberán registrarse en la primera construcción
real. **Windows 10/11 no probado ni validado; compatibilidad no garantizada.**
