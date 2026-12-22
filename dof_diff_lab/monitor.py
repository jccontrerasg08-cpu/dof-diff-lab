from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, timezone
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from typing import Callable
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, urlopen
import unicodedata

from .site import render_site

SCHEMA_VERSION = "1.1"
PARSER_VERSION = "1.1"
RULE_VERSION = "1.5"
EDITION = "matutina"


@dataclass(frozen=True)
class SourceResponse:
    status: int
    content_type: str
    body: bytes


@dataclass(frozen=True)
class MonitorResult:
    status: str
    note_count: int
    index_url: str
    normalized_sha256: str


class SourceError(ValueError):
    pass


class ParseError(ValueError):
    pass


class NoRecognizableEditionError(ParseError):
    """El índice oficial no trae fecha ni edición reconocibles."""


def build_index_url(publication_date: date) -> str:
    return (
        "https://dof.gob.mx/index_113.php?"
        f"year={publication_date:%Y}&month={publication_date:%m}&day={publication_date:%d}"
    )


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return sha256(value).hexdigest()


def normalized_text(value: str) -> str:
    return " ".join(value.split())


def folded_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").lower()


class OfficialIndexParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.notes: list[dict[str, object]] = []
        self.section: str | None = None
        self.issuer_primary: str | None = None
        self.issuer_secondary: str | None = None
        self.observed_edition = False
        self.visible_text: list[str] = []
        self._anchor_href: str | None = None
        self._anchor_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        href = dict(attrs).get("href")
        if href and "nota_detalle.php" in href:
            self._anchor_href = urljoin(self.base_url, href)
            self._anchor_parts = []

    def handle_data(self, data: str) -> None:
        value = normalized_text(data)
        if value:
            self.visible_text.append(value)
        if self._anchor_href is not None:
            self._anchor_parts.append(data)
            return
        self._update_context(value)

    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self._anchor_href is None:
            return
        title = normalized_text(" ".join(self._anchor_parts))
        href = self._anchor_href
        self._anchor_href = None
        self._anchor_parts = []
        if not title:
            return
        code = parse_qs(urlsplit(href).query).get("codigo", [None])[0]
        self.notes.append(
            {
                "code": code,
                "canonical_url": href,
                "title": title,
                "section": self.section,
                "issuer_primary": self.issuer_primary,
                "issuer_secondary": self.issuer_secondary,
            }
        )

    def _update_context(self, value: str) -> None:
        if not value or len(value) < 3 or value.startswith("Ver "):
            return
        folded = folded_text(value)
        if "fecha:" in folded and "edicion" in folded:
            self.observed_edition = True
        if folded in {"primera", "segunda", "tercera", "unica seccion"}:
            self.section = value
            return
        if value != value.upper() or any(character.islower() for character in value):
            return
        if value.startswith(("PODER ", "ORGANISMOS ", "TRIBUNAL ")):
            self.issuer_primary = value
            self.issuer_secondary = None
            return
        if self.issuer_primary and not any(token in folded for token in ("ver word", "ver imagen")):
            self.issuer_secondary = value


def looks_like_no_edition(text: str) -> bool:
    folded = folded_text(normalized_text(text))
    markers = (
        "sin publicaciones",
        "no existen publicaciones",
        "no existe publicacion",
        "no hay publicaciones",
        "sin edicion",
        "no existe edicion",
    )
    return any(marker in folded for marker in markers)


def tag(name: str, value: str, evidence: str, rule_id: str, confidence: str = "rule_match") -> dict[str, str]:
    return {
        "name": name,
        "value": value,
        "evidence": evidence,
        "rule_id": rule_id,
        "rule_version": RULE_VERSION,
        "confidence": confidence,
    }


def first_match(text: str, expressions: tuple[str, ...]) -> str | None:
    for expression in expressions:
        match = re.search(expression, text, flags=re.IGNORECASE)
        if match:
            return match.group(0)
    return None


# Tema de respaldo por emisor, solo cuando el título no da ninguno.
ISSUER_TOPICS = (
    ("fiscal", "hacienda y credito publico"),
    ("financial", "banco de mexico"),
    ("judicial", "fiscalia general"),
    ("judicial", "tribunal"),
    ("judicial", "poder judicial"),
    ("health", "seguro social"),
    ("health", "secretaria de salud"),
    ("environment", "medio ambiente"),
    ("electoral", "instituto nacional electoral"),
    ("land", "desarrollo agrario"),
)


def derive_tags(title: str, issuer: str | None = None) -> list[dict[str, str]]:
    folded = folded_text(title)
    tags: list[dict[str, str]] = []
    document_types = (
        ("acuerdo", (r"^acuerdo\b",)),
        ("decreto", (r"^decreto\b",)),
        ("resolucion", (r"^resolucion\b",)),
        ("norma", (r"^norma\b", r"\bnorma oficial mexicana\b", r"\bnmx[- ]")),
        ("convenio", (r"^convenio\b",)),
        ("aviso", (r"^aviso\b",)),
        ("circular", (r"^circular\b",)),
        ("sentencia", (r"^sentencia\b",)),
        ("convocatoria", (r"^convocatoria\b",)),
    )
    for value, expressions in document_types:
        evidence = first_match(folded, expressions)
        if evidence:
            tags.append(tag("document_type", value, evidence, f"document_type.{value}"))
            break
    else:
        tags.append(tag("document_type", "otro", title, "document_type.other", "low"))

    signals = (
        ("possible_modification", (r"\bmodifica\w*\b",)),
        ("possible_addition", (r"\badiciona\w*\b",)),
        ("possible_repeal", (r"\bderoga\w*\b",)),
        ("possible_abrogation", (r"\babroga\w*\b",)),
        ("contains_effective_date", (r"\bentra en vigor\b", r"\bvigencia\b")),
        ("contains_deadline", (r"\bplazo\b", r"\bfecha limite\b")),
        ("contains_call_for_bids", (r"\bconvocatoria\b", r"\blicitacion\b")),
        # Fe de erratas y notas aclaratorias corrigen una publicación anterior.
        ("correction", (r"^nota aclaratoria\b", r"^fe de erratas\b", r"^aclaracion\b")),
        # Proyectos abiertos a comentarios: hay un plazo para participar.
        ("public_consultation", (r"\bconsulta publica\b", r"^proyecto de norma\b")),
        # Indicadores y avisos que salen igual casi todos los días (tipo de cambio,
        # TIIE, INPC, UDI, CPP, estímulos a gasolinas). Marcarlos separa la rutina
        # de lo nuevo y ayuda a quitar duplicados al entrenar modelos.
        ("routine_publication", (
            r"^tipo de cambio para solventar\b", r"^tasas? de interes interbancarias? de equilibrio\b",
            r"^indice nacional de precios\b", r"^valor de la unidad de inversion\b",
            r"^costo porcentual promedio de captacion\b", r"^equivalencia de las monedas\b",
            r"\bestimulos? fiscal\w* aplicables? a la enajenacion de gasolinas\b",
            r"\bcuotas disminuidas del impuesto especial sobre produccion y servicios\b",
        )),
    )
    for value, expressions in signals:
        evidence = first_match(folded, expressions)
        if evidence:
            tags.append(tag("signal", value, evidence, f"signal.{value}"))

    topics = (
        ("fiscal", (r"\bfiscal(?:es)?\b", r"\bhacienda\b", r"\bimpuesto\w*\b", r"\btributari\w*\b", r"\bparticipaciones federales\b")),
        ("trade", (
            r"\bcomercio exterior\b", r"\baduan\w*\b", r"\barancel\w*\b", r"\bimportacion(?:es)?\b",
            r"\bexportacion(?:es)?\b", r"\bcuotas? compensatorias?\b", r"\b(?:anti)?dumping\b", r"\bligie\b",
            r"\breglas? de origen\b", r"\bcertificados? de origen\b", r"\btratado de libre comercio\b",
            r"\bt-mec\b", r"\bimmex\b", r"\bprosec\b", r"\bpadron de importadores\b",
            r"\bnumeros? de identificacion comercial\b", r"\bnico\b",
        )),
        ("labor", (r"\blaboral\b", r"\btrabajad\w*\b", r"\bempleo\b", r"\bsalarios? minimos?\b", r"\bcontrato ley\b")),
        ("health", (r"\bsalud\b", r"\bsanitari\w*\b", r"\bcofepris\b")),
        ("environment", (r"\bambient\w*\b", r"\becologi\w*\b", r"\bagua\w*\b")),
        ("energy", (r"\benergia\b", r"\bpetrol\w*\b", r"\belectric\w*\b", r"\bgasolin\w*\b", r"\bdiesel\b", r"\bcombustibles?\b")),
        ("financial", (
            r"\bfinancier\w*\b", r"\bbanco\b", r"\btiie\b", r"\btasas? de interes\b",
            r"\btipo de cambio\b", r"\bcaptacion\b", r"\bunidad(?:es)? de inversion\b",
            r"\bindice nacional de precios\b", r"\bseguros y fianzas\b", r"\bemisoras de valores\b",
            r"\bmercado de valores\b", r"\bahorro y prestamo\b", r"\binstituciones de credito\b",
            r"\buni(?:on|ones) de credito\b", r"\bbanca multiple\b", r"\bahorro para el retiro\b",
        )),
        ("public_procurement", (r"\blicitacion\b", r"\badquisicion\w*\b", r"\bcontratacion\b")),
        ("data_protection", (r"\bdatos personales\b", r"\bprivacidad\b")),
        ("judicial", (
            r"\bsentencia\b", r"\bsuprema corte\b", r"\bjuzgados?\b", r"\badministracion judicial\b", r"\bjuicio de amparo\b",
            r"\baccion de inconstitucionalidad\b", r"\bcontroversia constitucional\b", r"\bedicto\b",
        )),
        ("electoral", (r"\belectoral\w*\b",)),
        ("land", (
            r"\bexpropia\w*\b", r"\bejido\b", r"\bjuicio agrario\b", r"\bdotacion de tierras\b",
            r"\bterreno\w* nacional\w*\b", r"\bpropiedad nacional\b", r"\bocupacion temporal\b",
        )),
        ("intergovernmental", (r"^convenio\b",)),
        ("standards", (r"\bnorma oficial mexicana\b", r"\bnom-\d", r"\bnormas? mexicanas?\b")),
        ("gender", (r"\bmujeres\b", r"\bigualdad sustantiva\b", r"\bgenero\b")),
        ("public_integrity", (
            r"\banticorrupcion\b", r"\binhabilita\w*\b", r"\bservidor\w* public\w*\b",
            r"\bcodigo de (?:conducta|etica)\b", r"\babstenerse de aceptar\b",
        )),
        ("religious_affairs", (r"\basociacion(?:es)? religios\w*\b",)),
        ("transport", (
            r"\bportuari\w*\b", r"\bpuertos?\b", r"\baeropuert\w*\b", r"\baeroportuari\w*\b",
            r"\bcarreter\w*\b", r"\bferroviari\w*\b", r"\bautotransporte\b", r"\bcomunicaciones y transportes\b",
        )),
        ("intellectual_property", (r"\bdenominacion de origen\b", r"\bpropiedad industrial\b", r"\bderechos? de autor\b")),
        ("foreign_affairs", (r"\bconsul\b", r"\bexequatur\b", r"\bembajad\w*\b")),
        ("administrative_organization", (r"\bmanual (?:general )?de organizacion\b", r"\bestatuto organico\b", r"\breglamento interior\b")),
        ("administrative_calendar", (r"\binhabiles\b", r"\bno seran considerados como habiles\b", r"\bno se consideran habiles\b")),
    )
    for value, expressions in topics:
        evidence = first_match(folded, expressions)
        if evidence:
            tags.append(tag("topic", value, evidence, f"topic.{value}"))
    if not any(item["name"] == "topic" for item in tags) and issuer:
        # Si el título no dice el tema, el emisor suele decirlo; confianza baja.
        folded_issuer = folded_text(issuer)
        for value, fragment in ISSUER_TOPICS:
            if fragment in folded_issuer:
                tags.append(tag("topic", value, issuer, f"topic.issuer.{value}", "low"))
                break
    if not any(item["name"] == "topic" for item in tags):
        tags.append(tag("topic", "other", title, "topic.other", "low"))
    return tags


def note_key(note: dict[str, object]) -> str:
    code = note.get("code")
    return str(code) if isinstance(code, str) and code else str(note["canonical_url"])


def build_note(raw_note: dict[str, object]) -> dict[str, object]:
    title = str(raw_note["title"])
    note = {
        "code": raw_note.get("code"),
        "canonical_url": raw_note["canonical_url"],
        "title": title,
        "section": raw_note.get("section"),
        "issuer_primary": raw_note.get("issuer_primary"),
        "issuer_secondary": raw_note.get("issuer_secondary"),
        "tags": derive_tags(title, str(raw_note.get("issuer_secondary") or raw_note.get("issuer_primary") or "") or None),
    }
    note["record_sha256"] = sha256_bytes(canonical_bytes(note))
    return note


def parse_official_index(body: bytes, index_url: str) -> list[dict[str, object]]:
    text = body.decode("utf-8", errors="replace")
    parser = OfficialIndexParser(index_url)
    parser.feed(text)
    parser.close()
    records: dict[str, dict[str, object]] = {}
    for raw_note in parser.notes:
        note = build_note(raw_note)
        key = note_key(note)
        if key in records:
            raise ParseError(f"El índice contiene una nota duplicada: {key}")
        records[key] = note
    if not records and not parser.observed_edition:
        if looks_like_no_edition(" ".join(parser.visible_text)):
            return []
        raise NoRecognizableEditionError("El índice oficial no contiene fecha y edición reconocibles.")
    return [records[key] for key in sorted(records)]


def load_catalog(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("notes"), list):
        raise ParseError(f"El catálogo previo no tiene el esquema esperado: {path}")
    return value


def diff_catalogs(previous: dict[str, object] | None, current: dict[str, object]) -> dict[str, list[dict[str, object]]]:
    previous_notes = previous.get("notes", []) if previous else []
    previous_by_key = {note_key(note): note for note in previous_notes if isinstance(note, dict)}
    current_by_key = {note_key(note): note for note in current["notes"] if isinstance(note, dict)}
    return {
        "added": [current_by_key[k] for k in sorted(current_by_key.keys() - previous_by_key.keys())],
        "removed": [previous_by_key[k] for k in sorted(previous_by_key.keys() - current_by_key.keys())],
        "modified": [current_by_key[k] for k in sorted(current_by_key.keys() & previous_by_key.keys()) if current_by_key[k].get("record_sha256") != previous_by_key[k].get("record_sha256")],
    }


def render_diff(publication_date: date, changes: dict[str, list[dict[str, object]]]) -> str:
    sections = [f"# Monitor DOF — {publication_date.isoformat()}\n"]
    labels = (("added", "Altas"), ("removed", "Bajas"), ("modified", "Modificaciones"))
    if not any(changes.values()):
        return "\n".join((*sections, "Sin cambios en el catálogo normalizado.\n"))
    for key, label in labels:
        notes = changes[key]
        sections.append(f"## {label} ({len(notes)})\n")
        for note in notes:
            sections.append(f"- [{note_key(note)}] {note['title']} — {note['canonical_url']}\n")
    return "\n".join(sections)


def build_insights(notes: list[dict[str, object]]) -> dict[str, dict[str, int]]:
    by_document_type: dict[str, int] = {}
    by_topic: dict[str, int] = {}
    by_issuer: dict[str, int] = {}
    for note in notes:
        issuer = note.get("issuer_secondary") or note.get("issuer_primary") or "SIN_EMISOR"
        by_issuer[str(issuer)] = by_issuer.get(str(issuer), 0) + 1
        for item in note["tags"]:
            if item["name"] == "document_type":
                by_document_type[item["value"]] = by_document_type.get(item["value"], 0) + 1
            if item["name"] == "topic":
                by_topic[item["value"]] = by_topic.get(item["value"], 0) + 1
    return {"by_document_type": dict(sorted(by_document_type.items())), "by_topic": dict(sorted(by_topic.items())), "by_issuer": dict(sorted(by_issuer.items()))}


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical_bytes(value))


def fetch_official_index(url: str, attempts: int = 3, opener: Callable[..., object] = urlopen, sleeper: Callable[[float], None] = time.sleep) -> SourceResponse:
    if attempts < 1:
        raise ValueError("attempts debe ser al menos 1.")
    request = Request(url, headers={"User-Agent": "dof-diff-lab-monitor/1.1 (+https://github.com/jccontrerasg08-cpu/dof-diff-lab)"})
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            with opener(request, timeout=30) as response:
                return SourceResponse(status=response.status, content_type=response.headers.get_content_type(), body=response.read())
        except OSError as error:
            last_error = error
            if attempt + 1 < attempts:
                sleeper(float(2**attempt))
    raise SourceError(f"No se pudo consultar el índice oficial del DOF: {last_error}") from last_error


def run_monitor(publication_date: date, root: Path, fetch: Callable[[str], SourceResponse] = fetch_official_index) -> MonitorResult:
    index_url = build_index_url(publication_date)
    response = fetch(index_url)
    if response.status != 200:
        raise SourceError(f"El índice oficial respondió HTTP {response.status}.")
    if "html" not in response.content_type:
        raise SourceError(f"El índice oficial respondió con MIME inesperado: {response.content_type}.")
    raw_sha256 = sha256_bytes(response.body)
    notes = parse_official_index(response.body, index_url)
    date_key = publication_date.isoformat()
    normalized_path = root / "data" / "normalized" / date_key / "matutina.json"
    previous = load_catalog(normalized_path)
    catalog = {"schema_version": SCHEMA_VERSION, "source": {"name": "DOF official index", "index_url": index_url, "publication_date": date_key, "edition": EDITION}, "notes": notes}
    changes = diff_catalogs(previous, catalog)
    status = "no_edition" if not notes else ("changed" if any(changes.values()) else "no_change")
    normalized_sha256 = sha256_bytes(canonical_bytes(catalog))
    write_json(normalized_path, catalog)
    insights = build_insights(notes)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "parser_version": PARSER_VERSION,
        "status": status,
        "generated_at": utc_now(),
        "publication_date": date_key,
        "edition": EDITION,
        "note_count": len(notes),
        "source": {"index_url": index_url, "http_status": response.status, "content_type": response.content_type, "raw_sha256": raw_sha256, "raw_retained": False, "raw_size": len(response.body)},
        "normalized_path": str(normalized_path.relative_to(root)),
        "normalized_sha256": normalized_sha256,
        "insights": insights,
    }
    manifest_path = root / "data" / "manifests" / date_key / "matutina.json"
    write_json(manifest_path, manifest)
    diff_path = root / "data" / "diffs" / f"{date_key}.md"
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    diff_text = f"# Monitor DOF — {date_key}\n\nSin publicaciones en el índice oficial para esta edición.\n" if status == "no_edition" else render_diff(publication_date, changes)
    diff_path.write_text(diff_text, encoding="utf-8")
    state_path = root / "data" / "state" / "latest.json"
    write_json(state_path, {"status": status, "publication_date": date_key, "edition": EDITION, "normalized_sha256": normalized_sha256, "manifest_path": str(manifest_path.relative_to(root)), "updated_at": manifest["generated_at"]})
    site_path = root / "site" / "index.html"
    site_path.parent.mkdir(parents=True, exist_ok=True)
    site_path.write_text(render_site(manifest, notes), encoding="utf-8")
    (site_path.parent / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return MonitorResult(status, len(notes), index_url, normalized_sha256)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Captura y cataloga una edición oficial del DOF.")
    parser.add_argument("--date", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    parser.add_argument("--root", type=Path, default=Path("."))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        result = run_monitor(args.date, args.root.resolve())
    except (OSError, ValueError) as error:
        print(f"error: {error}")
        return 2
    print(json.dumps({"status": result.status, "note_count": result.note_count, "index_url": result.index_url, "normalized_sha256": result.normalized_sha256}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
