"""Baseline reproducible de la auditoría (solo lectura, sin dependencias).

Mide lo que los ratchets deben vigilar: capturas ``except Exception``
(totales y silenciosas ``except: pass``), entradas del ratchet BLE001
en ``pyproject.toml``, ficheros productivos más grandes, ratio de
``def`` con anotación de retorno (aprox. por línea), conteo de tests y,
si existe ``coverage.xml``, su tasa global. Uso:
``venv/bin/python scripts/audit_metrics.py`` (o ``make metrics``).
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SILENT_RE = re.compile(r"except Exception[^\n]*\n\s*pass\b")
_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+\w+")


def _prod_files() -> list[Path]:
    files = [ROOT / "main.py"]
    for folder in ("core", "ui"):
        files.extend(sorted((ROOT / folder).glob("*.py")))
    return [f for f in files if f.is_file()]


def main() -> int:
    files = _prod_files()
    total_except = 0
    silent = 0
    total_defs = 0
    annotated = 0
    sized: list[tuple[int, str]] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()
        total_except += text.count("except Exception")
        silent += len(_SILENT_RE.findall(text))
        defs = [ln for ln in lines if _DEF_RE.match(ln)]
        total_defs += len(defs)
        annotated += sum(1 for ln in defs if "->" in ln)
        sized.append((len(lines), str(path.relative_to(ROOT))))
    sized.sort(reverse=True)

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    ble_entries = pyproject.count('"BLE001"')

    test_files = sorted((ROOT / "tests").glob("test_*.py"))
    test_defs = sum(
        p.read_text(encoding="utf-8", errors="ignore").count("def test_")
        for p in test_files
    )

    print("== DevHub audit metrics ==")
    print(f"ficheros productivos (core+ui+main): {len(files)}")
    print(f"except Exception: {total_except} (silenciosos 'pass': {silent})")
    print(f"entradas BLE001 en pyproject (ratchet): {ble_entries}")
    if total_defs:
        pct = 100.0 * annotated / total_defs
        print(f"def con '->' (aprox.): {annotated}/{total_defs} ({pct:.1f}%)")
    print(f"tests: {test_defs} en {len(test_files)} ficheros")
    print("ficheros más grandes:")
    for count, name in sized[:10]:
        print(f"  {count:5d}  {name}")

    coverage = ROOT / "coverage.xml"
    if coverage.is_file():
        try:
            root_el = ET.parse(coverage).getroot()
            line_rate = float(root_el.get("line-rate") or 0) * 100
            branch_rate = float(root_el.get("branch-rate") or 0) * 100
            print(f"coverage.xml: line {line_rate:.1f}% branch {branch_rate:.1f}%")
        except ET.ParseError as exc:
            print(f"coverage.xml ilegible: {exc}", file=sys.stderr)
    else:
        print("coverage.xml: ausente (ejecuta la suite con --cov para medir)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
