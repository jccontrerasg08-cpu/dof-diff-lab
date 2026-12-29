from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
from typing import Callable
from zoneinfo import ZoneInfo
from urllib.error import HTTPError

from .calendar_mx import no_edition_basis
from .corpus import build_corpus, search_corpus
from .discovery import DiscoveryDisabled, tavily_search
from .monitor import (
    folded_text,
    SCHEMA_VERSION,
    MonitorResult,
    NoRecognizableEditionError,
    SourceResponse,
    build_index_url,
    build_insights,
    canonical_bytes,
    derive_tags,
    diff_catalogs,
    fetch_official_index,
    load_catalog,
    render_diff,
    render_site,
    run_monitor,
    sha256_bytes,
    utc_now,
    write_json,
)
from .sources import fetch_sidof_notes, sidof_notes_url
from .trade_watch import parse_iso_date, scan_trade_candidates


def _canonical_sidof_note(note: dict[str, object]) -> dict[str, object]:
    title = str(note["title"])
    title_available = bool(note.get("title_available", True))
    value = {
        "code": str(note.get("code") or ""),
        "canonical_url": str(note["canonical_url"]),
        "source_api_url": note.get("source_api_url"),
        "title": title,
        "title_available": title_available,
        "section": note.get("section"),
        "issuer_primary": note.get("issuer_primary"),
        "issuer_secondary": note.get("issuer_secondary"),
        "source_id": "sidof",
        "has_html": bool(note.get("has_html", False)),
        "has_document": bool(note.get("has_document", False)),
        "has_image": bool(note.get("has_image", False)),
        "page_start": note.get("page_start"),
        "page_end": note.get("page_end"),
        "journal_code": note.get("journal_code"),
        "tags": derive_tags(title, str(note.get("issuer_secondary") or note.get("issuer_primary") or "") or None) if title_available else [],
    }
    value["record_sha256"] = sha256_bytes(canonical_bytes(value))
    return value


def _write_sidof_date(publication_date: date, root: Path, notes: list[dict[str, object]]) -> dict[str, object]:
    date_key = publication_date.isoformat()
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for note in notes:
        grouped[str(note.get("edition") or "desconocida")].append(_canonical_sidof_note(note))

    flattened: list[dict[str, object]] = []
    changed_any = False
    edition_manifests: list[str] = []
    for edition in sorted(grouped):
        canonical_notes = sorted(grouped[edition], key=lambda item: (str(item.get("code") or ""), str(item["canonical_url"])))
        flattened.extend(canonical_notes)
        normalized_path = root / "data" / "normalized" / date_key / f"{edition}.json"
        previous = load_catalog(normalized_path)
        catalog = {
            "schema_version": SCHEMA_VERSION,
            "source": {
                "name": "SIDOF open data",
                "source_id": "sidof",
                "publication_date": date_key,
                "edition": edition,
                "index_url": sidof_notes_url(publication_date),
            },
            "notes": canonical_notes,
        }
        changes = diff_catalogs(previous, catalog)
        changed = any(changes.values())
        changed_any = changed_any or changed
        write_json(normalized_path, catalog)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "parser_version": "sidof-1.1",
            "status": "changed" if changed else "no_change",
            "generated_at": utc_now(),
            "publication_date": date_key,
            "edition": edition,
            "note_count": len(canonical_notes),
            "source": {"source_id": "sidof", "authority": "primary", "url": catalog["source"]["index_url"]},
            "normalized_path": str(normalized_path.relative_to(root)),
            "normalized_sha256": sha256_bytes(canonical_bytes(catalog)),
            "insights": build_insights(canonical_notes),
        }
        manifest_path = root / "data" / "manifests" / date_key / f"{edition}.json"
        write_json(manifest_path, manifest)
        edition_manifests.append(str(manifest_path.relative_to(root)))
        diff_path = root / "data" / "diffs" / f"{date_key}-{edition}.md"
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        diff_path.write_text(render_diff(publication_date, changes), encoding="utf-8")

    status = "changed" if changed_any else "no_change"
    summary = {
        "status": status,
        "publication_date": date_key,
        "source_id": "sidof",
        "editions": sorted(grouped),
        "note_count": len(flattened),
        "manifests": edition_manifests,
        "updated_at": utc_now(),
    }
    write_json(root / "data" / "state" / "latest.json", summary)
    site_manifest = {"status": status, "publication_date": date_key, "note_count": len(flattened), "insights": build_insights(flattened)}
    site_path = root / "site" / "index.html"
    site_path.parent.mkdir(parents=True, exist_ok=True)
    site_path.write_text(render_site(site_manifest, flattened), encoding="utf-8")
    (site_path.parent / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return summary


SIDOF_NO_CONTENT_STATUS = 406


def _sidof_reports_no_content(error: BaseException | None) -> int | None:
    """Estado HTTP si SIDOF respondió «sin contenido» para la fecha; None si fue otro error.

    Observado el 2026-11-15 (domingo) y el 2026-11-16 (feriado): SIDOF contesta
    HTTP 406 Not Acceptable al listado de notas de un día sin edición, mientras el
    índice del DOF responde 200 sin edición reconocible. Solo ese código cuenta;
    cualquier otro error (tiempo agotado, 5xx, 403, 404) sigue fallando cerrado.
    """
    cause = getattr(error, "__cause__", None)
    if isinstance(cause, HTTPError) and cause.code == SIDOF_NO_CONTENT_STATUS:
        return cause.code
    return None


MEXICO_CITY = ZoneInfo("America/Mexico_City")


def _dof_reports_no_data(publication_date: date, dof_response: SourceResponse, today: date | None = None) -> str | None:
    """'dof_sin_datos' si el índice de una fecha ya pasada dice «No hay datos para la fecha seleccionada».

    Observado el 2026-05-05: día hábil sin edición, SIDOF sin notas y dof.gob.mx
    con ese aviso. Para el día en curso no cuenta, porque el índice muestra lo
    mismo antes de que salga la edición.
    """
    today = today or datetime.now(MEXICO_CITY).date()
    text = folded_text(dof_response.body.decode("utf-8", errors="replace"))
    if publication_date < today and "no hay datos para la fecha seleccionada" in text:
        return "dof_sin_datos"
    return None


def _write_confirmed_no_edition(publication_date: date, root: Path, dof_response: SourceResponse, basis: str, sidof_status: int | None = None) -> dict[str, object]:
    date_key = publication_date.isoformat()
    edition = "matutina"
    normalized_path = root / "data" / "normalized" / date_key / f"{edition}.json"
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "source": {
            "name": "SIDOF + DOF cross-check",
            "source_id": "sidof+dof_index",
            "publication_date": date_key,
            "edition": edition,
            "sidof_url": sidof_notes_url(publication_date),
            "dof_index_url": build_index_url(publication_date),
        },
        "notes": [],
    }
    write_json(normalized_path, catalog)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "parser_version": "hybrid-1.1",
        "status": "no_edition",
        "generated_at": utc_now(),
        "publication_date": date_key,
        "edition": edition,
        "note_count": 0,
        "source": {
            "source_id": "sidof+dof_index",
            "authority": "primary",
            "sidof_empty": sidof_status is None,
            "sidof_http_status": sidof_status,
            "no_edition_basis": basis,
            "sidof_url": sidof_notes_url(publication_date),
            "dof_index_url": build_index_url(publication_date),
            "dof_http_status": dof_response.status,
            "dof_content_type": dof_response.content_type,
            "dof_raw_sha256": sha256_bytes(dof_response.body),
            "dof_raw_retained": False,
        },
        "normalized_path": str(normalized_path.relative_to(root)),
        "normalized_sha256": sha256_bytes(canonical_bytes(catalog)),
        "insights": build_insights([]),
    }
    manifest_path = root / "data" / "manifests" / date_key / f"{edition}.json"
    write_json(manifest_path, manifest)
    diff_path = root / "data" / "diffs" / f"{date_key}.md"
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    diff_path.write_text(f"# Monitor DOF — {date_key}\n\nSin publicaciones confirmadas para la fecha consultada.\n", encoding="utf-8")
    summary = {
        "status": "no_edition",
        "publication_date": date_key,
        "source_id": "sidof+dof_index",
        "editions": [],
        "note_count": 0,
        "manifests": [str(manifest_path.relative_to(root))],
        "updated_at": manifest["generated_at"],
    }
    write_json(root / "data" / "state" / "latest.json", summary)
    site_path = root / "site" / "index.html"
    site_path.parent.mkdir(parents=True, exist_ok=True)
    site_path.write_text(render_site({"status": "no_edition", "publication_date": date_key, "note_count": 0, "insights": build_insights([])}, []), encoding="utf-8")
    (site_path.parent / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return summary


def sync_date(
    publication_date: date,
    root: Path,
    sidof_fetch: Callable[[date], list[dict[str, object]]] = fetch_sidof_notes,
    dof_fetch: Callable[[str], SourceResponse] = fetch_official_index,
) -> dict[str, object]:
    sidof_error: OSError | ValueError | None = None
    try:
        notes = sidof_fetch(publication_date)
    except (OSError, ValueError) as error:
        sidof_error = error
        notes = []

    if notes:
        return _write_sidof_date(publication_date, root, notes)

    index_url = build_index_url(publication_date)
    dof_response = dof_fetch(index_url)
    try:
        result: MonitorResult = run_monitor(publication_date, root, fetch=lambda _url: dof_response)
    except NoRecognizableEditionError:
        # Fail-closed: SIDOF respondio sin error y sin notas, el indice DOF no trae
        # fecha/edicion reconocibles y la fecha es fin de semana o feriado oficial.
        basis = no_edition_basis(publication_date) or _dof_reports_no_data(publication_date, dof_response)
        sidof_status = _sidof_reports_no_content(sidof_error)
        if basis is not None and (sidof_error is None or sidof_status is not None):
            return _write_confirmed_no_edition(publication_date, root, dof_response, basis, sidof_status)
        # Diagnóstico para el registro de la corrida (stderr): por qué no se confirmó la ausencia.
        print(
            json.dumps(
                {
                    "diagnostico": "no_edition_no_confirmado",
                    "fecha": publication_date.isoformat(),
                    "base_sin_edicion": basis,
                    "sidof_error": str(sidof_error) if sidof_error else None,
                    "dof_http_status": dof_response.status,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        raise
    return {
        "status": result.status,
        "publication_date": publication_date.isoformat(),
        "source_id": "dof_index",
        "note_count": result.note_count,
        "sidof_error": str(sidof_error) if sidof_error else None,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DOF Intelligence: sync, corpus search and optional official-domain discovery.")
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="Sync one date from SIDOF with DOF HTML fallback.")
    sync.add_argument("--date", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    sync.add_argument("--root", type=Path, default=Path("."))

    build = sub.add_parser("build", help="Rebuild the local SQLite FTS corpus.")
    build.add_argument("--root", type=Path, default=Path("."))
    build.add_argument("--database", type=Path, default=Path(".tmp/dof-corpus.sqlite3"))

    search = sub.add_parser("search", help="Search a built local corpus.")
    search.add_argument("query")
    search.add_argument("--database", type=Path, default=Path(".tmp/dof-corpus.sqlite3"))
    search.add_argument("--limit", type=int, default=10)

    triage = sub.add_parser(
        "triage",
        help="Inspect local normalized DOF titles for possible tariff/trade change candidates (no network).",
    )
    triage.add_argument("--root", type=Path, default=Path("."))
    triage.add_argument("--start", type=parse_iso_date, default=None)
    triage.add_argument("--end", type=parse_iso_date, default=None)
    triage.add_argument("--limit", type=int, default=1000)
    triage.add_argument(
        "--text-dir",
        type=Path,
        default=None,
        help="Folder with AAAA-MM-DD.jsonl.gz files from the texto-AAAA-MM releases; adds notes whose body cites tariff items.",
    )

    discover = sub.add_parser("discover", help="Optional Tavily discovery restricted to official DOF/SIDOF domains.")
    discover.add_argument("query")
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        if args.command == "sync":
            result = sync_date(args.date, args.root.resolve())
        elif args.command == "build":
            count = build_corpus(args.root.resolve() / "data" / "normalized", args.database)
            result = {"database": str(args.database), "documents": count}
        elif args.command == "search":
            result = {"results": search_corpus(args.database, args.query, args.limit)}
        elif args.command == "triage":
            result = scan_trade_candidates(
                args.root.resolve() / "data" / "normalized",
                start=args.start,
                end=args.end,
                limit=args.limit,
                text_dir=args.text_dir,
            )
        else:
            result = {"urls": tavily_search(args.query)}
    except (DiscoveryDisabled, OSError, ValueError, sqlite3.Error) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())