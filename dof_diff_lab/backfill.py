"""Fechas pasadas por completar, de la más reciente a la más vieja.

Una fecha está completa cuando tiene manifiesto de SIDOF (no solo del índice
HTML del DOF) y, si tuvo notas, su archivo de texto en el release. El workflow de historial completa unas pocas por corrida,
así el corpus crece hacia atrás sin intervención y sin saturar las fuentes.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
import json
from pathlib import Path


def _manifests(folder: Path) -> list[dict[str, object]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def _note_count(folder: Path) -> int:
    return sum(int(m.get("note_count") or 0) for m in _manifests(folder))


def _index_only(folder: Path) -> bool:
    """Captured only from the DOF HTML index, without SIDOF.

    The index lists only the main notes (no avisos and sometimes no evening
    edition), so those days are captured again once SIDOF answers.
    """
    manifests = _manifests(folder)
    return bool(manifests) and all("sidof" not in str((m.get("source") or {}).get("source_id") or "") for m in manifests)


def missing_dates(root: Path, start: date, today: date, limit: int, have_text: frozenset[str] = frozenset()) -> list[date]:
    manifests = root / "data" / "manifests"
    found: list[date] = []
    day = today - timedelta(days=1)
    while day >= start and len(found) < limit:
        folder = manifests / day.isoformat()
        if not folder.is_dir() or _index_only(folder) or (day.isoformat() not in have_text and _note_count(folder) > 0):
            found.append(day)
        day -= timedelta(days=1)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lista fechas por completar (sin manifiesto o sin texto).")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--have-text", type=Path, help="Archivo con los nombres de assets ya subidos, uno por línea.")
    args = parser.parse_args(argv)
    names = args.have_text.read_text(encoding="utf-8").split() if args.have_text else []
    have = frozenset(name.removesuffix(".jsonl.gz") for name in names)
    for day in missing_dates(args.root, args.start, args.today, args.limit, have):
        print(day.isoformat())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
