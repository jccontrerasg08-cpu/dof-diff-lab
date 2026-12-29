"""Fechas pasadas por completar, de la más reciente a la más vieja.

Una fecha está completa cuando tiene manifiesto de SIDOF (no solo del índice
HTML del DOF) y, si tuvo notas, su archivo de texto en el release. Las fechas
anteriores a --git-start no se guardan en git: para ellas solo cuenta el
archivo de texto, que el historial sube aunque el día no tenga notas. Un día con texto
pero sin índice `AAAA-MM-DD.sin-texto.json` (capturado antes de guardar la versión
en Word) se vuelve a procesar con Word: desde --git-start en su turno, y antes de
esa fecha solo con el cupo que sobra. El workflow de historial completa unas pocas por corrida,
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


def missing_dates(
    root: Path,
    start: date,
    today: date,
    limit: int,
    have_text: frozenset[str] = frozenset(),
    git_start: date | None = None,
    have_index: frozenset[str] | None = None,
) -> list[date]:
    """Antes de git_start los días no se guardan en git: solo cuenta su archivo
    de texto en el release (vacío si el día no tuvo notas)."""
    manifests = root / "data" / "manifests"
    found: list[date] = []
    day = today - timedelta(days=1)
    while day >= start and len(found) < limit:
        folder = manifests / day.isoformat()
        if git_start is not None and day < git_start:
            pending = day.isoformat() not in have_text
        else:
            pending = not folder.is_dir() or _index_only(folder) or (day.isoformat() not in have_text and _note_count(folder) > 0)
            # Desde git_start, un día con texto pero sin índice (capturado antes de
            # guardar el Word) va en orden con los demás, no al final del historial.
            if have_index is not None and day.isoformat() in have_text and day.isoformat() not in have_index:
                pending = True
        if pending:
            found.append(day)
        day -= timedelta(days=1)
    # Con el cupo que sobra, días con texto pero sin índice: les falta el Word.
    # Solo si se dio la lista de índices (sin ella no se sabe cuáles faltan).
    day = today - timedelta(days=1)
    while have_index is not None and day >= start and len(found) < limit:
        name = day.isoformat()
        if name in have_text and name not in have_index and day not in found:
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
    parser.add_argument("--git-start", type=date.fromisoformat, default=None, help="Fecha desde la que los metadatos se guardan en git.")
    args = parser.parse_args(argv)
    names = args.have_text.read_text(encoding="utf-8").split() if args.have_text else []
    have = frozenset(name.removesuffix(".jsonl.gz") for name in names if name.endswith(".jsonl.gz"))
    have_index = frozenset(name.removesuffix(".sin-texto.json") for name in names if name.endswith(".sin-texto.json"))
    for day in missing_dates(args.root, args.start, args.today, args.limit, have, args.git_start, have_index):
        print(day.isoformat())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
