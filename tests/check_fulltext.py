from __future__ import annotations

from datetime import date
import gzip
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dof_diff_lab.web_watch import ResponseTooLarge
from dof_diff_lab.fulltext import references, extract_note, extract_note_text, fetch_day, fetch_word, word_text, note_url, write_jsonl_gz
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

# Otras notas traen un documento HTML completo dentro del div (21/12/2026, código 5808314).
EMBEDDED = """<div id="DivDetalleNota"><!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01//EN">
<html><head><title>TASAS de interés interbancarias de equilibrio</title></head><body>
<div style=""><h1><span>TASAS</span><span> </span><span>de interés interbancarias de equilibrio.</span></h1>
<div class="Texto"><span>la TIIE a 28 días fue de 6.5047%;</span><span> </span><span>a 91 días, 6.5391%.</span></div>
</div></body></html><br/><table><tr><td>En el documento que usted está visualizando ...</td></tr></table></div>"""

# Lista del art. 4 del decreto T-MEC (05/09/2022, código 5663487), recortada: la
# descripción de 1901.90.04 viene en dos párrafos dentro de una sola celda.
TABLE = """<div id="DivDetalleNota"><div><p>ARTÍCULO 4. La importación ...</p>
<table><tr><td><p>Fracción</p></td><td><p>Descripción</p></td><td><p>Observaciones</p></td></tr>
<tr><td><p>0105.11.03</p></td><td><p>Recién nacidos, de tres días o menos.</p></td><td><p>Únicamente cuando no necesiten alimento durante su transporte.</p></td></tr>
<tr><td><p>1901.90.04</p></td><td><p>Preparaciones ... en la preparación de</p><p>alimentos o postres, por ejemplo.</p></td><td><p>&nbsp;</p></td></tr>
<tr><td></td><td></td><td></td></tr></table></div></div>"""


def main() -> None:
    text = extract_note_text(PAGE)
    assert text.startswith('DECRETO por el que se expropia la superficie del ejido "Maxcanú".'), text
    assert "Tren Maya, S\n" not in text  # título recortado de primer nivel fuera
    assert "PRIMERO. Se expropia \"Maxcanú\"." in text
    assert "usted está visualizando" not in text
    assert "x()" not in text
    assert extract_note_text(EMBEDDED) == (
        "TASAS de interés interbancarias de equilibrio.\n"
        "la TIIE a 28 días fue de 6.5047%; a 91 días, 6.5391%."
    ), extract_note_text(EMBEDDED)
    # Las tablas salen como filas de celdas; la del aviso legal y las de una fila no.
    assert extract_note(PAGE)[1] == []
    text, tables = extract_note(TABLE)
    assert tables == [[
        ["Fracción", "Descripción", "Observaciones"],
        ["0105.11.03", "Recién nacidos, de tres días o menos.", "Únicamente cuando no necesiten alimento durante su transporte."],
        ["1901.90.04", "Preparaciones ... en la preparación de alimentos o postres, por ejemplo.", ""],
    ]], tables
    # El texto no cambia (mismo text_sha256 que antes de guardar tablas).
    assert text.splitlines()[-2:] == ["Preparaciones ... en la preparación de", "alimentos o postres, por ejemplo."], text
    for empty in ("<html><body>sin cuerpo</body></html>", '<div id="DivDetalleNota"> solo título </div>'):
        assert extract_note_text(empty) is None

    refs = references(
        "Se modifica la fracción arancelaria 8471.30.01 y la 0201.10.01; la 8471.30.01 otra vez. "
        "Aplica la NOM-051-SCFI/SSA1-2010, la NOM-EM-001-SE-2026 y el PROY-NOM-019-SICT2/2026. No son fracciones: 1,234.56, 12.3456.78.90 ni 2026-12-21. "
        "Publicado en el Diario Oficial de la Federación el 7 de junio de 2022 y en el DIARIO OFICIAL DE LA FEDERACION del 31 de febrero de 2020."
    )
    assert refs == {
        "tariff_items": ["0201.10.01", "8471.30.01"],
        "noms": ["NOM-051-SCFI/SSA1-2010", "NOM-EM-001-SE-2026", "PROY-NOM-019-SICT2/2026"],
        "cited_dof_dates": ["2022-06-07"],
    }, refs

    # Casos reales de notas del DOF (código entre paréntesis) y negativos.
    real = references(
        "excepto lo comprendido en la fracción arancelaria 8414.30.06.\n00\n"  # fin de oración (5608676)
        "y 8701.94.05.00.\n"  # NICO con puntos (5608676)
        "Pza 1.2345.67.89 y 12345.67.89\n"  # números más largos: no son fracciones
        "conforme a la NOM-08-TUR-2002 y la NOM-012-SCT-2-2017\n"  # NOM de dos dígitos y con guion
        "NOM-016- trunca\n"  # NOM incompleta: no cuenta
        "publicado en el DOF el 24 de marzo de 2020 (5595832); "
        "en el Diario Oficial de la Federación, el día 29 de diciembre del 2022 (5745680); "
        "entrará en vigor el 1o. de julio de 2020, según el DOF el 1o. de julio de 2020; "
        "el 31 de junio de 2020 en el DOF no existe."
    )
    assert real["tariff_items"] == ["8414.30.06", "8701.94.05"], real
    assert real["noms"] == ["NOM-012-SCT-2-2017", "NOM-08-TUR-2002"], real
    assert real["cited_dof_dates"] == ["2020-03-24", "2020-07-01", "2022-12-29"], real
    day = date(2026, 12, 21)
    assert note_url("5808277", day) == "https://dof.gob.mx/nota_detalle.php?codigo=5808277&fecha=21/12/2026"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        folder = root / "data" / "normalized" / day.isoformat()
        folder.mkdir(parents=True)
        notes = [{"code": "5808277", "title": "Decreto"}, {"code": "1", "title": "Imagen"}, {"code": "2", "title": "Caída"},
                 {"code": "3", "title": "Anexo enorme"}]
        (folder / "matutina.json").write_text(json.dumps({"notes": notes}), encoding="utf-8")

        def fake(url: str) -> SourceResponse:
            if "codigo=2&" in url:
                raise SourceError("request failed after 3 attempts")
            if "codigo=3&" in url:
                raise ResponseTooLarge("response exceeds 20971520 bytes")
            body = PAGE if "5808277" in url else "<html></html>"
            return SourceResponse(200, "text/html", "utf-8", url, body.encode("utf-8"))

        records, without_html, failures = fetch_day(day, root, fetcher=fake)
        assert [r["code"] for r in records] == ["5808277"]
        assert records[0]["edition"] == "matutina" and len(records[0]["text_sha256"]) == 64
        # El registro coincide con el esquema publicado en docs/dataset.schema.json.
        import re
        schema = json.loads((Path(__file__).resolve().parents[1] / "docs" / "dataset.schema.json").read_text(encoding="utf-8"))
        # «tables» es opcional: solo va en las notas que traen tablas.
        assert set(records[0]) == set(schema["required"]) == set(schema["properties"]) - {"tables"}
        for key, rule in schema["properties"].items():
            if "pattern" in rule:
                assert re.match(rule["pattern"], records[0][key]), key
        assert without_html == ["1", "3"]
        assert len(failures) == 1 and failures[0].startswith("2:")

        # Índice de notas sin texto completo: solo imagen, más de 20 MB y solo título
        # (como la LIGIE de 2022, cuyo cuerpo es solo el encabezado).
        (folder / "vespertina.json").write_text(json.dumps({"notes": [{"code": "4", "title": "Decreto por el que se expide la Ley."}]}), encoding="utf-8")
        only_title = '<div id="DivDetalleNota"><div><h1>DECRETO por el que se expide la Ley</h1></div></div>'
        fake_all = lambda url: SourceResponse(200, "text/html", "utf-8", url, only_title.encode()) if "codigo=4&" in url else fake(url)
        missing: list[dict] = []
        records_m, _, _ = fetch_day(day, root, fetcher=fake_all, missing=missing)
        assert "4" in [r["code"] for r in records_m]  # se guarda igual en el dataset
        assert {m["code"]: m["reason"] for m in missing} == {"1": "sin_html", "3": "mas_de_20_mb", "4": "solo_titulo"}
        assert all(m["document_url"] == f"https://dof.gob.mx/nota_to_doc.php?codnota={m['code']}" for m in missing)
        (folder / "vespertina.json").unlink()
        # Sin título en SIDOF, el índice y el registro dicen null, no el «Nota DOF N» de relleno.
        (folder / "vespertina.json").write_text(json.dumps({"notes": [
            {"code": "5", "title": "Nota DOF 5", "title_available": False},
            {"code": "6", "title": "Nota DOF 6", "title_available": False}]}), encoding="utf-8")
        page6 = '<div id="DivDetalleNota"><div><p>ACUERDO por el que se da a conocer algo.</p></div></div>'
        def no_title(url):
            if "codigo=6&" in url:
                return SourceResponse(200, "text/html", "utf-8", url, page6.encode())
            if "codigo=5&" in url:
                return SourceResponse(200, "text/html", "utf-8", url, b"<html></html>")
            return fake(url)
        missing_t: list[dict] = []
        records_t, _, _ = fetch_day(day, root, fetcher=no_title, missing=missing_t)
        assert [m["title"] for m in missing_t if m["code"] == "5"] == [None], missing_t
        assert [r["title"] for r in records_t if r["code"] == "6"] == [None], records_t
        (folder / "vespertina.json").unlink()

        # Versión en Word: solo se guarda un .doc real (firma OLE); una falla o una
        # página de error deja word_file en None, y sin ningún .doc no hay zip.
        import zipfile
        doc = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 10
        def fake_doc(url: str) -> SourceResponse:
            if url.endswith("=3"):
                raise ResponseTooLarge("response exceeds 20971520 bytes")
            return SourceResponse(200, "application/msword", None, url, doc if url.endswith("=1") else b"<html>error</html>")
        word = root / "w.zip"
        assert fetch_word(missing, word, fetcher=fake_doc) == 1
        assert {m["code"]: m["word_file"] for m in missing} == {"1": "1.doc", "3": None, "4": None}
        with zipfile.ZipFile(word) as archive:
            assert archive.namelist() == ["1.doc"] and archive.read("1.doc") == doc
        first_zip = word.read_bytes()
        fetch_word(missing, word, fetcher=fake_doc)
        assert word.read_bytes() == first_zip  # mismos bytes en cada corrida
        assert fetch_word([dict(missing[1])], word, fetcher=fake_doc) == 0 and not word.exists()

        # Tres notas y ninguna con cuerpo: posible cambio de página, es falla.
        changed = lambda url: SourceResponse(200, "text/html", "utf-8", url, b"<html><div id='Nuevo'></div></html>")
        (folder / "vespertina.json").write_text(json.dumps({"notes": [{"code": c} for c in "789"]}), encoding="utf-8")
        records_v, without_v, failures_v = fetch_day(day, root, fetcher=changed)
        assert records_v == [] and len(without_v) == 7 and failures_v and "cambio de página" in failures_v[-1]
        (folder / "vespertina.json").unlink()

        first, second = root / "a.jsonl.gz", root / "b.jsonl.gz"
        write_jsonl_gz(records, first)
        write_jsonl_gz(records, second)
        assert first.read_bytes() == second.read_bytes()
        assert json.loads(gzip.decompress(first.read_bytes()))["code"] == "5808277"

        # Día incompleto: no se escribe archivo, para reintentarlo después.
        # Día con notas solo imagen: archivo vacío. Día sin notas: nada.
        import dof_diff_lab.fulltext as fulltext
        real = fulltext.fetch_day
        for result, exit_code, written in (
            ((records, [], ["2: caída"]), 1, False),
            (([], ["1"], []), 0, True),
            (([], [], []), 0, False),
        ):
            fulltext.fetch_day = lambda *args, _r=result, **kwargs: _r
            out = root / "salida"
            assert fulltext.main(["--date", "2026-12-21", "--root", str(root), "--output", str(out)]) == exit_code
            assert (out / "2026-12-21.jsonl.gz").exists() is written, result
            # El índice acompaña siempre al archivo del día (vacío si no faltó texto):
            # marca el día como procesado con Word.
            assert (out / "2026-12-21.sin-texto.json").exists() is written, result
            if written:
                assert json.loads((out / "2026-12-21.sin-texto.json").read_text(encoding="utf-8")) == []
                (out / "2026-12-21.jsonl.gz").unlink()
                (out / "2026-12-21.sin-texto.json").unlink()
        # Con notas sin texto, el índice las lista y el zip trae su Word.
        def with_missing(*args, missing=None, **kwargs):
            missing.append({"code": "1", "reason": "sin_html", "document_url": "https://dof.gob.mx/nota_to_doc.php?codnota=1"})
            return ([], ["1"], [])
        fulltext.fetch_day = with_missing
        real_fetch = fulltext._fetch_url
        fulltext._fetch_url = lambda url, **kwargs: fake_doc(url)
        out = root / "indice"
        assert fulltext.main(["--date", "2026-12-21", "--root", str(root), "--output", str(out)]) == 0
        assert json.loads((out / "2026-12-21.sin-texto.json").read_text(encoding="utf-8")) == [
            {"code": "1", "reason": "sin_html", "document_url": "https://dof.gob.mx/nota_to_doc.php?codnota=1", "word_file": "1.doc"}]
        assert (out / "2026-12-21.word.zip").exists()
        fulltext._fetch_url = real_fetch
        # --mark-empty: el historial marca como hecho un día viejo sin notas.
        fulltext.fetch_day = lambda *args, **kwargs: ([], [], [])
        out = root / "vacio"
        assert fulltext.main(["--date", "2020-01-01", "--root", str(root), "--output", str(out), "--mark-empty"]) == 0
        assert gzip.decompress((out / "2020-01-01.jsonl.gz").read_bytes()) == b""
        fulltext.fetch_day = real

    # Texto de los Word: mismos campos de referencia que el archivo del día; un
    # .txt vacío o que no salió se omite, y sin LibreOffice no se hace nada.
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / "2022-06-07.word.zip"
        import zipfile
        with zipfile.ZipFile(zip_path, "w") as archive:
            for code in ("1", "2", "3"):
                archive.writestr(f"{code}.doc", b"doc")
        missing = [{"code": c, "edition": "vespertina", "title": "T", "url": f"https://dof.gob.mx/nota_detalle.php?codigo={c}&fecha=07/06/2022",
                    "document_url": f"https://dof.gob.mx/nota_to_doc.php?codnota={c}", "word_file": f"{c}.doc"} for c in ("1", "2", "3")]
        missing.append({"code": "4", "word_file": None})

        def convert(docs, folder):
            assert sorted(d.name for d in docs) == ["1.doc", "2.doc", "3.doc"]
            (folder / "1.txt").write_text("\ufeffDECRETO   por el que se expide la Ley\n\n8703.23.02\tUsados\n", encoding="utf-8")
            (folder / "2.txt").write_text("  \n", encoding="utf-8")

        records = word_text(missing, zip_path, date(2022, 6, 7), convert=convert)
        assert [r["code"] for r in records] == ["1"], records
        assert records[0]["text"] == "DECRETO por el que se expide la Ley\n8703.23.02 Usados", records[0]["text"]
        assert records[0]["tariff_items"] == ["8703.23.02"] and len(records[0]["text_sha256"]) == 64
        assert records[0]["document_url"].endswith("codnota=1")
        import dof_diff_lab.fulltext as fulltext
        real_which = fulltext.shutil.which
        fulltext.shutil.which = lambda name: None
        assert word_text(missing, zip_path, date(2022, 6, 7)) == []
        fulltext.shutil.which = real_which



def check_section_entries() -> None:
    """La entrada sin título ni HTML de una sección del índice se marca como sección, no como nota."""
    from dof_diff_lab.fulltext import _note_missing
    missing: list = []
    section = {"title": "Nota DOF 5809016", "title_available": False, "issuer_secondary": "PRESIDENCIA DE LA REPUBLICA"}
    note = {"title": "Decreto por el que se expropia", "title_available": True, "issuer_secondary": "PRESIDENCIA DE LA REPUBLICA"}
    _note_missing(missing, section, "5809016", "matutina", "https://dof.gob.mx/x", "sin_html")
    _note_missing(missing, note, "5809017", "matutina", "https://dof.gob.mx/y", "sin_html")
    _note_missing(missing, section, "5654292", "matutina", "https://dof.gob.mx/z", "solo_titulo")
    assert missing[0]["kind"] == "seccion" and missing[0]["issuer_secondary"] == "PRESIDENCIA DE LA REPUBLICA"
    assert "kind" not in missing[1] and "kind" not in missing[2]

if __name__ == "__main__":
    main()
    check_section_entries()
