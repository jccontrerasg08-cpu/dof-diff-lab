from __future__ import annotations

import gzip
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dof_diff_lab.fulltext import write_jsonl_gz
from dof_diff_lab.month_index import read_jsonl_gz, update


def note(code, day, text="Texto largo", **extra):
    return {"code": code, "publication_date": day, "title": f"Nota {code}", "text": text,
            "text_sha256": "x" * 64, "tariff_items": [], **extra}


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        index = tmp / "2026-12.indice.jsonl.gz"
        d23, d24 = tmp / "2026-12-23.jsonl.gz", tmp / "2026-12-24.jsonl.gz"
        write_jsonl_gz([note("2", "2026-12-23", tables=[[["a", "b"], ["c", "d"]]]), note("1", "2026-12-23")], d23)
        write_jsonl_gz([note("3", "2026-12-24", tariff_items=["7209.16.01"])], d24)

        # Sin índice previo: se crea con las notas del día, sin texto ni tablas.
        assert update(index, d24, "2026-12-24") == 1
        assert update(index, d23, "2026-12-23") == 3
        rows = read_jsonl_gz(index)
        assert [(r["publication_date"], r["code"]) for r in rows] == [
            ("2026-12-23", "1"), ("2026-12-23", "2"), ("2026-12-24", "3")]
        assert all("text" not in r and "tables" not in r for r in rows)
        assert rows[2]["tariff_items"] == ["7209.16.01"] and rows[0]["text_sha256"] == "x" * 64

        # Repetir un día lo reemplaza, no lo duplica.
        write_jsonl_gz([note("1", "2026-12-23")], d23)
        assert update(index, d23, "2026-12-23") == 2
        assert [r["code"] for r in read_jsonl_gz(index)] == ["1", "3"]

        # Mismo contenido, mismos bytes (gzip sin fecha).
        first = index.read_bytes()
        update(index, d23, "2026-12-23")
        assert index.read_bytes() == first

        # Un día vacío deja sus notas fuera; un índice vacío o ausente no falla.
        empty = tmp / "vacio.jsonl.gz"
        write_jsonl_gz([], empty)
        assert update(index, empty, "2026-12-24") == 1
        assert read_jsonl_gz(tmp / "no-existe.jsonl.gz") == []
        with gzip.open(index, "rt", encoding="utf-8") as fh:
            assert all(json.loads(line) for line in fh)
    print("month_index: ok")


if __name__ == "__main__":
    main()
