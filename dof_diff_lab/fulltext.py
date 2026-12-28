"""Texto completo de las notas del DOF para un día, como JSONL comprimido.

Lee las notas ya normalizadas en data/normalized/AAAA-MM-DD/, baja la página
oficial de cada nota en dof.gob.mx y guarda solo el texto del cuerpo
(div#DivDetalleNota). El resultado va fuera de git, pensado para subirse como
asset de un release.
"""
from __future__ import annotations

import argparse
from datetime import date
import gzip
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Callable
import zipfile

from .monitor import derive_tags
from .web_watch import ResponseTooLarge, SourceError, SourceResponse, _fetch_url

DISCLAIMER = "En el documento que usted está visualizando"
MIN_NOTES_FOR_LAYOUT_CHECK = 3
_BLOCK_TAGS = {"p", "br", "div", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "li"}


# Fracción arancelaria de la TIGIE (8 dígitos, p. ej. 8471.30.01) y clave de
# Norma Oficial Mexicana o su proyecto (p. ej. NOM-051-SCFI/SSA1-2010,
# NOM-EM-001-SE-2026, PROY-NOM-019-SICT2/2026).
# La fracción puede cerrar una oración ("fracción arancelaria 8414.30.06.") o
# venir como NICO con puntos ("8701.94.05.00"): en ambos casos cuenta la
# fracción; lo que no cuenta es un número más largo (p. ej. 1.2345.67.89).
_TARIFF_ITEM = re.compile(r"(?<![\d.])(\d{4}\.\d{2}\.\d{2})(?:\.\d{2})?(?!\d|\.\d)")
# Las NOM anteriores a 2000 usan dos dígitos (NOM-08-TUR-2002) y algunas llevan
# guion dentro del emisor (NOM-012-SCT-2-2017).
_NOM = re.compile(r"\b(?:PROY-)?NOM-(?:EM-)?\d{2,3}-[A-Z0-9]+(?:[/-][A-Z0-9]+)*?[-/](?:19|20)\d{2}\b")

# Fechas de publicaciones anteriores citadas como "Diario Oficial de la
# Federación el 7 de junio de 2022", para enlazar una nota con las que modifica.
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
           "septiembre", "octubre", "noviembre", "diciembre")
# También "en el DOF el 5 de septiembre de 2022", "1o. de julio" y "del 2022".
_DOF_DATE = re.compile(
    r"(?:Diario Oficial de la Federaci[oó]n|\bDOF\b)[^.;]{0,40}?\b(\d{1,2})(?:o|º|°)?\.? de ("
    + "|".join(_MONTHS) + r") (?:de |del )?(\d{4})",
    re.IGNORECASE,
)


def _iso(day: str, month: str, year: str) -> str | None:
    try:
        return date(int(year), _MONTHS.index(month.lower()) + 1, int(day)).isoformat()
    except ValueError:
        return None


def references(text: str) -> dict[str, list[str]]:
    """Fracciones arancelarias, NOM y fechas del DOF citadas en el texto, sin repetir y ordenadas."""
    return {
        "tariff_items": sorted(set(_TARIFF_ITEM.findall(text))),
        "noms": sorted(set(_NOM.findall(text))),
        "cited_dof_dates": sorted({d for m in _DOF_DATE.findall(text) if (d := _iso(*m))}),
    }


def document_url(code: str) -> str:
    """Versión en Word de la nota que ofrece dof.gob.mx (trae tablas y anexos
    que la página HTML a veces no incluye)."""
    return f"https://dof.gob.mx/nota_to_doc.php?codnota={code}"


def note_url(code: str, publication_date: date) -> str:
    return f"https://dof.gob.mx/nota_detalle.php?codigo={code}&fecha={publication_date:%d/%m/%Y}"


class _NoteParser(HTMLParser):
    # El cuerpo vive en divs anidados dentro de #DivDetalleNota. El texto suelto
    # en el primer nivel es un título recortado y el aviso legal va en una tabla
    # de primer nivel, así que solo se toma texto desde el segundo nivel de div.
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = False
        self.depth = 0
        self.hidden = 0
        self.parts: list[str] = []
        # Tablas del cuerpo como filas de celdas: en el texto cada celda queda en
        # su propio renglón y no se distingue una observación de una descripción
        # partida en dos párrafos.
        self.open_tables: list[list[list[list[str]]]] = []
        self.tables: list[list[list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self.hidden += 1
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif dict(attrs).get("id") == "DivDetalleNota":
                self.found = True
                self.depth = 1
        if self.depth >= 2 and tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif self.depth >= 2 and tag == "td":
            self.parts.append("\t")
        if self.depth >= 2:
            if tag == "table":
                self.open_tables.append([])
            elif tag == "tr" and self.open_tables:
                self.open_tables[-1].append([])
            elif tag in ("td", "th") and self.open_tables and self.open_tables[-1]:
                self.open_tables[-1][-1].append([])
            elif tag in _BLOCK_TAGS and (cell := self._cell()) is not None:
                cell.append(" ")  # párrafos de una celda, separados

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        if tag == "table" and self.open_tables:
            rows = [[" ".join("".join(cell).split()) for cell in row] for row in self.open_tables.pop()]
            rows = [row for row in rows if any(row)]
            # Solo tablas de verdad: dos filas y dos columnas como mínimo.
            if len(rows) >= 2 and max(map(len, rows)) >= 2 and not any(DISCLAIMER in c for row in rows for c in row):
                self.tables.append(rows)
        if tag == "div" and self.depth:
            self.depth -= 1

    def handle_data(self, data: str) -> None:
        if self.depth >= 2 and not self.hidden:
            self.parts.append(data)
            if (cell := self._cell()) is not None:
                cell.append(data)

    def _cell(self) -> list[str] | None:
        """Celda abierta de la tabla más interna, si la hay."""
        if self.open_tables and self.open_tables[-1] and self.open_tables[-1][-1]:
            return self.open_tables[-1][-1][-1]
        return None


def extract_note(html: str) -> tuple[str | None, list[list[list[str]]]]:
    """Texto del cuerpo de la nota (None si la página no trae cuerpo en HTML,
    por ejemplo notas publicadas solo como imagen) y sus tablas, cada una como
    lista de filas y cada fila como lista de celdas."""
    parser = _NoteParser()
    parser.feed(html)
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    text = "\n".join(line for line in lines if line).split(DISCLAIMER, 1)[0].strip()
    return (text or None), (parser.tables if text else [])


def extract_note_text(html: str) -> str | None:
    return extract_note(html)[0]


def _decode(response: SourceResponse) -> str:
    try:
        return response.body.decode(response.charset or "utf-8")
    except (LookupError, UnicodeDecodeError):
        return response.body.decode("latin-1")


def fetch_day(
    publication_date: date,
    root: Path,
    fetcher: Callable[[str], SourceResponse] = lambda url: _fetch_url(url, timeout=30, attempts=3),
    missing: list[dict[str, object]] | None = None,
) -> tuple[list[dict[str, object]], list[str], list[str]]:
    """Devuelve (registros, códigos sin texto HTML, fallas de red o HTTP).

    Si se pasa ``missing``, agrega ahí una entrada por cada nota cuyo texto no
    quedó completo (solo imagen, más de 20 MB o solo el título), con la liga
    a su versión en Word, para que quien use el dataset sepa que existe."""
    day = root / "data" / "normalized" / publication_date.isoformat()
    records: list[dict[str, object]] = []
    without_html: list[str] = []
    failures: list[str] = []
    for path in sorted(day.glob("*.json")):
        for note in json.loads(path.read_text(encoding="utf-8")).get("notes", []):
            code = str(note["code"])
            url = note_url(code, publication_date)
            try:
                text, tables = extract_note(_decode(fetcher(url)))
            except ResponseTooLarge:
                # Notas de más de 20 MB (casi siempre anexos escaneados): no
                # cambian al reintentar, así que no deben dejar el día sin subir.
                without_html.append(code)
                _note_missing(missing, note, code, path.stem, url, "mas_de_20_mb")
                continue
            except SourceError as exc:
                failures.append(f"{code}: {exc}")
                continue
            if text is None:
                without_html.append(code)
                _note_missing(missing, note, code, path.stem, url, "sin_html")
                continue
            if _only_title(text, _title(note)):
                # La página trae solo el encabezado (p. ej. la LIGIE de 2022, cuyo
                # texto está en un anexo): se guarda igual y se avisa aparte.
                _note_missing(missing, note, code, path.stem, url, "solo_titulo")
            records.append({
                "code": code,
                "publication_date": publication_date.isoformat(),
                "edition": path.stem,
                "title": _title(note),
                # Etiquetas con las reglas actuales, para que el dataset no dependa
                # de la versión de reglas con que se capturó la nota.
                "tags": derive_tags(str(_title(note) or ""), note.get("issuer_secondary") or note.get("issuer_primary")),
                "issuer_primary": note.get("issuer_primary"),
                "issuer_secondary": note.get("issuer_secondary"),
                "url": url,
                "text": text,
                # Solo si la nota trae tablas: no agranda las demás líneas.
                **({"tables": tables} if tables else {}),
                **references(text),
                "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
            })
    # Si ninguna de varias notas trae cuerpo, lo probable es que dof.gob.mx
    # cambió su página, no que todas sean imagen: se trata como falla para no
    # sellar el día con un archivo vacío.
    if not records and len(without_html) >= MIN_NOTES_FOR_LAYOUT_CHECK:
        failures.append(f"ninguna de {len(without_html)} notas trajo cuerpo HTML; posible cambio de página")
    return records, without_html, failures


def _title(note: dict) -> str | None:
    """Título oficial, o None si SIDOF no lo trae (el normalizado guarda «Nota DOF N» de relleno)."""
    return note.get("title") if note.get("title_available", True) else None


def _only_title(text: str, title: object) -> bool:
    simplify = lambda value: " ".join(str(value or "").casefold().split()).rstrip(".")
    return bool(title) and simplify(text) == simplify(title)


def _note_missing(missing: list[dict[str, object]] | None, note: dict, code: str, edition: str, url: str, reason: str) -> None:
    if missing is not None:
        entry = {"code": code, "edition": edition, "title": _title(note), "reason": reason,
                 "url": url, "document_url": document_url(code)}
        # SIDOF lista, por cada sección del índice (p. ej. «SECRETARIA DE ECONOMIA»), una entrada sin título
        # ni HTML: su Word es el de toda la sección, con el texto de todas sus notas. No es una nota más.
        if reason == "sin_html" and entry["title"] is None:
            entry |= {"kind": "seccion", "issuer_secondary": note.get("issuer_secondary")}
        missing.append(entry)


# Las LIGIE y otros anexos grandes pasan de los 20 MB de una página; el Word
# se acepta hasta 100 MB (cada release de GitHub admite archivos de 2 GB).
MAX_WORD_BYTES = 100 * 1024 * 1024
# Los .doc de Word 97-2003 empiezan con la firma OLE.
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def fetch_word(
    missing: list[dict[str, object]],
    path: Path,
    fetcher: Callable[[str], SourceResponse] = lambda url: _fetch_url(url, timeout=120, attempts=2, max_bytes=MAX_WORD_BYTES),
) -> int:
    """Baja la versión en Word de cada nota sin texto completo y las guarda en
    un zip. Marca en cada entrada ``word_file`` (nombre dentro del zip, o None
    si no se pudo). Una falla aquí no detiene el día: el texto ya está listo."""
    saved = 0
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in missing:
            entry["word_file"] = None
            try:
                body = fetcher(str(entry["document_url"])).body
            except SourceError:
                continue
            if not body.startswith(_OLE_MAGIC):
                continue
            name = f"{entry['code']}.doc"
            # Fecha fija: mismo contenido, mismos bytes.
            archive.writestr(zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0)), body, zipfile.ZIP_DEFLATED)
            entry["word_file"] = name
            saved += 1
    if not saved:
        path.unlink()
    return saved


def word_text(missing: list[dict[str, object]], zip_path: Path, publication_date: date,
              convert: Callable[[list[Path], Path], None] | None = None) -> list[dict[str, object]]:
    """Texto de cada Word del zip, con los mismos campos de referencia que el
    archivo del día. Usa LibreOffice (``soffice``); si no está instalado, no
    hace nada. Una falla aquí no detiene el día: el Word ya está guardado."""
    if convert is None:
        if not shutil.which("soffice"):
            print("Sin LibreOffice: no se extrae el texto de los Word.", file=sys.stderr)
            return []
        convert = _soffice_to_text
    entries = {e["word_file"]: e for e in missing if e.get("word_file")}
    if not entries or not zip_path.exists():
        return []
    records: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with zipfile.ZipFile(zip_path) as archive:
            docs = []
            for name in sorted(entries):
                archive.extract(name, folder)
                docs.append(folder / name)
        try:
            convert(docs, folder)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"No se pudo convertir los Word: {exc}", file=sys.stderr)
            return []
        for name, entry in sorted(entries.items()):
            out = folder / (Path(name).stem + ".txt")
            if not out.exists():
                continue
            raw = out.read_text(encoding="utf-8-sig", errors="replace")
            text = "\n".join(line for line in (" ".join(l.split()) for l in raw.splitlines()) if line)
            if not text:
                continue
            records.append({
                "code": str(entry["code"]),
                "publication_date": publication_date.isoformat(),
                "edition": entry.get("edition"),
                "title": entry.get("title"),
                "url": entry.get("url"),
                "document_url": entry.get("document_url"),
                **({"kind": "seccion", "issuer_secondary": entry.get("issuer_secondary")} if entry.get("kind") == "seccion" else {}),
                "text": text,
                **references(text),
                "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
            })
    return records


def _soffice_to_text(docs: list[Path], folder: Path) -> None:
    # Una sola llamada para todos los Word del día; la LIGIE (32 MB) tarda menos de un minuto.
    subprocess.run(["soffice", "--headless", "--convert-to", "txt:Text (encoded):UTF8", "--outdir", str(folder), *map(str, docs)],
                   check=True, timeout=1800, capture_output=True)


def write_jsonl_gz(records: list[dict[str, object]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records)
    # Sin nombre ni fecha en la cabecera: mismo contenido, mismos bytes.
    with open(path, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as out:
        out.write(lines.encode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Texto completo de las notas del DOF de un día.")
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--output", type=Path, default=Path("tmp/texto"))
    parser.add_argument("--mark-empty", action="store_true", help="Escribir el archivo aunque el día no tenga notas (marca el día como hecho en el historial).")
    args = parser.parse_args(argv)
    missing: list[dict[str, object]] = []
    records, without_html, failures = fetch_day(args.date, args.root, missing=missing)
    out = args.output / f"{args.date.isoformat()}.jsonl.gz"
    # Solo días completos: si una nota falló no se escribe el archivo, así su
    # ausencia en el release hace que la próxima corrida lo vuelva a intentar.
    # Un día con notas pero todas solo imagen deja un archivo vacío, para no
    # reintentarlo para siempre.
    if not failures and (records or without_html or args.mark_empty):
        write_jsonl_gz(records, out)
        # Versión en Word de las notas sin texto, y su índice, junto al archivo del
        # día. El índice se escribe siempre (vacío si no hubo), porque marca el día
        # como procesado con Word para el historial.
        if missing:
            word_zip = args.output / f"{args.date.isoformat()}.word.zip"
            if fetch_word(missing, word_zip):
                # Texto de esos Word, aparte del archivo del día (otra fuente: el .doc).
                word_records = word_text(missing, word_zip, args.date)
                if word_records:
                    write_jsonl_gz(word_records, args.output / f"{args.date.isoformat()}.word.jsonl.gz")
        index = args.output / f"{args.date.isoformat()}.sin-texto.json"
        index.write_text(json.dumps(sorted(missing, key=lambda m: m["code"]), ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(records)} notas con texto en {out}; {len(without_html)} sin texto HTML; {len(failures)} fallas")
    if without_html:
        print("Sin texto HTML (p. ej. solo imagen o nota de más de 20 MB): " + ", ".join(without_html))
    for failure in failures:
        print(failure, file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
