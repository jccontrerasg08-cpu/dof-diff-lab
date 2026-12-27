"""Índice mensual liviano del texto del DOF: las notas del mes sin `text` ni `tables`.

Sirve para buscar por fecha, tema, fracción o título en muchos días sin bajar el
archivo completo de cada día. Se rehace al subir un día: quita las líneas de esa
fecha y pone las del archivo nuevo.
"""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

from dof_diff_lab.fulltext import write_jsonl_gz

HEAVY = ("text", "tables")


def read_jsonl_gz(path: Path) -> list[dict]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


def update(index: Path, day_file: Path, day: str) -> int:
    """Pone en `index` las notas de `day_file` (sin texto) en lugar de las de `day`."""
    rows = [r for r in read_jsonl_gz(index) if r.get("publication_date") != day]
    rows += [{k: v for k, v in r.items() if k not in HEAVY} for r in read_jsonl_gz(day_file)]
    rows.sort(key=lambda r: (r.get("publication_date") or "", r.get("code") or ""))
    write_jsonl_gz(rows, index)
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Actualiza el índice mensual sin texto con un día.")
    parser.add_argument("--index", required=True, type=Path)
    parser.add_argument("--day-file", required=True, type=Path)
    parser.add_argument("--date", required=True)
    args = parser.parse_args(argv)
    total = update(args.index, args.day_file, args.date)
    print(f"{args.index}: {total} notas en el índice del mes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
