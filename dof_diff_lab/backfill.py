"""Fechas pasadas que todavía no tienen manifiesto, de la más reciente a la más vieja.

El workflow de historial las sincroniza de a pocas por corrida, así el corpus
crece hacia atrás sin intervención y sin saturar las fuentes oficiales.
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path


def missing_dates(root: Path, start: date, today: date, limit: int) -> list[date]:
    manifests = root / "data" / "manifests"
    have = {path.name[:10] for path in manifests.glob("*")} if manifests.exists() else set()
    found: list[date] = []
    day = today - timedelta(days=1)
    while day >= start and len(found) < limit:
        if day.isoformat() not in have:
            found.append(day)
        day -= timedelta(days=1)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lista fechas sin manifiesto para recuperar.")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--today", type=date.fromisoformat, default=date.today())
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    for day in missing_dates(args.root, args.start, args.today, args.limit):
        print(day.isoformat())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
