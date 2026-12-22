from __future__ import annotations

from datetime import date
import gzip
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dof_diff_lab.fulltext import extract_note_text, fetch_day, note_url, write_jsonl_gz
from dof_diff_lab.web_watch import SourceError, SourceResponse

# Misma forma que una nota real de dof.gob.mx (21/12/2026, código 5808277), recortada.
PAGE = """<html><body><table><tr><td>DOF: 21/12/2026</td></tr><tr><td>
<div id="DivDetalleNota" align="justify">
  DECRETO por el que se expropia ... a favor de Tren Maya, S
  <div style=""> <h1> DECRETO por el que se expropia la superficie del ejido "Maxcanú".</h1>
    <p class="Texto"> 1. Que, mediante resolución presidencial ...</p>
    <table><tr><td><p>Núm.</p></td><td><p>Acción</p></td></tr></table>
  </div>
  <div style=""><p class="Texto"> PRIMERO. Se expropia &quot;Maxcanú&quot;.</p><script>x()</script></div>
  <table><tr><td>En el documento que usted está visualizando puede haber texto ...</td></tr></table>
</div></td></tr></table></body></html>"""


def main() -> None:
    text = extract_note_text(PAGE)
    assert text.startswith('DECRETO por el que se expropia la superficie del ejido "Maxcanú".'), text
    assert "Tren Maya, S\n" not in text  # título recortado de primer nivel fuera
    assert "PRIMERO. Se expropia \"Maxcanú\"." in text
    assert "usted está visualizando" not in text
    assert "x()" not in text
    for bad in ("<html><body>sin cuerpo</body></html>", '<div id="DivDetalleNota"> solo título </div>'):
        try:
            extract_note_text(bad)
        except SourceError:
            pass
        else:
            raise AssertionError("una página sin cuerpo debe fallar")

    day = date(2026, 12, 21)
    assert note_url("5808277", day) == "https://dof.gob.mx/nota_detalle.php?codigo=5808277&fecha=21/12/2026"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folder = root / "data" / "normalized" / day.isoformat()
        folder.mkdir(parents=True)
        notes = [{"code": "5808277", "title": "Decreto"}, {"code": "1", "title": "Rota"}]
        (folder / "matutina.json").write_text(json.dumps({"notes": notes}), encoding="utf-8")

        def fake(url: str) -> SourceResponse:
            body = PAGE if "5808277" in url else "<html></html>"
            return SourceResponse(200, "text/html", "utf-8", url, body.encode("utf-8"))

        records, failures = fetch_day(day, root, fetcher=fake)
        assert [r["code"] for r in records] == ["5808277"]
        assert records[0]["edition"] == "matutina" and len(records[0]["text_sha256"]) == 64
        assert len(failures) == 1 and failures[0].startswith("1:")

        first, second = root / "a.jsonl.gz", root / "b.jsonl.gz"
        write_jsonl_gz(records, first)
        write_jsonl_gz(records, second)
        assert first.read_bytes() == second.read_bytes()
        assert json.loads(gzip.decompress(first.read_bytes()))["code"] == "5808277"


if __name__ == "__main__":
    main()
