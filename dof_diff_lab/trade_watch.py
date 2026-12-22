"""Offline trade watch over previously normalized DOF catalogs.

Looks at the title of each note and, when the full-text files from the monthly
``texto-AAAA-MM`` releases are given, at the tariff items (fracciones) the body
cites. The text signal finds notes whose title says nothing about tariffs, the
gap that a title-only watch (like arancel-mx's watch_dof) cannot close.

A match is a review CANDIDATE, never a certified legal change. This module
does not fetch official sites, infer effect/validity or modify arancel-mx data.
It does not read private systems or create GitHub issues.
"""
from __future__ import annotations

from datetime import date
import gzip
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

from .monitor import folded_text

SCHEMA_VERSION = "1.0"
RULE_VERSION = "trade-title-v2"
TEXT_RULE_ID = "trade-text-v1.tariff.01"
OFFICIAL_HOSTS = frozenset({"dof.gob.mx", "www.dof.gob.mx", "sidof.segob.gob.mx"})

# Specific title signals only. General issuer/agency or "importación"
# alone is insufficient evidence that tariff or customs policy changed.
RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "tariff",
        "priority_review",
        (
            r"\bligie\b",
            r"\btigie\b",
            r"\bnico\b",
            r"\bfraccion(?:es)? arancelaria(?:s)?\b",
            r"(?<!no )\barancel(?:es|aria|arias|ario|arios)?\b",
            r"\btarifa de la ley de los impuestos generales de importacion y de exportacion\b",
        ),
    ),
    (
        "trade_regulation",
        "review",
        (
            r"\breglas generales de comercio exterior\b",
            r"\brgce\b",
            r"\bregulaciones y restricciones no arancelarias\b",
            r"\brrna\b",
            r"\bpermisos? previos? de (?:importacion|exportacion)\b",
            r"\bcupos? (?:de )?(?:importacion|exportacion|arancelarios?)\b",
            # Remedios comerciales (v2): antidumping, cuotas compensatorias y
            # salvaguardas. arancel-mx los analiza aparte de las tasas generales.
            r"\b(?:anti)?dumping\b",
            r"\bcuotas? compensatorias?\b",
            r"\bsalvaguardas?\b",
        ),
    ),
)
def _official_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname in OFFICIAL_HOSTS
            and parts.username is None
            and parts.password is None
            and parts.port is None
        )
    except ValueError:
        return False


def _date(value: str) -> date:
    try:
        result = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Expected ISO publication date YYYY-MM-DD") from exc
    if result.isoformat() != value:
        raise ValueError("Expected ISO publication date YYYY-MM-DD")
    return result


def title_signals(title: str) -> list[dict[str, str]]:
    """Return reproducible explicit word/phrase matches, no legal inference."""
    folded = folded_text(title)
    result: list[dict[str, str]] = []
    for family, priority, patterns in RULES:
        for index, expression in enumerate(patterns, start=1):
            match = re.search(expression, folded, flags=re.IGNORECASE)
            if match:
                result.append(
                    {
                        "rule_id": f"{RULE_VERSION}.{family}.{index:02d}",
                        "family": family,
                        "priority": priority,
                        "matched_text": match.group(0),
                        "evidence_surface": "title",
                    }
                )
                break  # one evidence item per family to limit noise
    return result


def _cited_tariff_items(text_dir: Path, publication_date: date) -> dict[str, list[str]]:
    """Code -> fracciones cited in the note body, from AAAA-MM-DD.jsonl.gz."""
    path = text_dir / f"{publication_date.isoformat()}.jsonl.gz"
    if not path.exists():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        rows = [json.loads(line) for line in handle if line.strip()]
    return {str(row["code"]): list(row.get("tariff_items") or []) for row in rows}


def text_signal(tariff_items: list[str]) -> dict[str, str]:
    return {
        "rule_id": TEXT_RULE_ID,
        "family": "tariff",
        "priority": "priority_review",
        "matched_text": ", ".join(tariff_items[:5]) + (" …" if len(tariff_items) > 5 else ""),
        "evidence_surface": "text",
    }


def scan_trade_candidates(
    normalized_root: Path,
    *,
    start: date | None = None,
    end: date | None = None,
    limit: int = 1000,
    text_dir: Path | None = None,
) -> dict[str, Any]:
    """Read ONLY local normalized catalogs. Returns stable JSON-compatible data.

    A missing dataset is not proof of no publications. A malformed catalog
    fails closed. Missing titles and non-official URLs are counted but never
    silently promoted. Results are sorted by publication date, edition, code,
    URL so repeated scans are identical.
    """
    if start is not None and end is not None and start > end:
        raise ValueError("start date must be on or before end date")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
        raise ValueError("limit must be an integer in 1..10000")
    root = Path(normalized_root)
    files = sorted(root.glob("*/*.json"))
    candidates: list[dict[str, Any]] = []
    catalog_count = eligible_notes = excluded_missing_title = excluded_invalid_url = notes_with_text = 0
    seen: set[tuple[str, str, str, str]] = set()

    for path in files:
        publication_date = _date(path.parent.name)
        if start is not None and publication_date < start:
            continue
        if end is not None and publication_date > end:
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("notes"), list):
            raise ValueError(f"Invalid normalized catalog: {path}")
        source = payload.get("source")
        if not isinstance(source, dict) or source.get("publication_date") != publication_date.isoformat():
            raise ValueError(f"Catalog source date does not match path: {path}")
        edition = source.get("edition")
        if not isinstance(edition, str) or edition != path.stem:
            raise ValueError(f"Catalog edition does not match path: {path}")
        catalog_count += 1
        cited = _cited_tariff_items(Path(text_dir), publication_date) if text_dir is not None else {}
        for note in payload["notes"]:
            if not isinstance(note, dict):
                raise ValueError(f"Invalid DOF record in: {path}")
            title = note.get("title")
            if note.get("title_available", True) is False or not isinstance(title, str) or not title.strip():
                excluded_missing_title += 1
                continue
            url = note.get("canonical_url")
            if not _official_url(url):
                excluded_invalid_url += 1
                continue
            eligible_notes += 1
            code = note.get("code")
            code = str(code) if code is not None else ""
            signals = title_signals(title)
            title_match = bool(signals)
            if code in cited:
                notes_with_text += 1
            tariff_items = cited.get(code, [])
            if tariff_items and not any(signal["family"] == "tariff" for signal in signals):
                signals.append(text_signal(tariff_items))
            if not signals:
                continue
            key = (publication_date.isoformat(), edition, code, str(url))
            if key in seen:
                raise ValueError(f"Duplicate DOF note key: {key}")
            seen.add(key)
            priority = "priority_review" if any(
                signal["priority"] == "priority_review" for signal in signals
            ) else "review"
            candidate = {
                "publication_date": publication_date.isoformat(),
                "edition": edition,
                "code": code,
                "title": title,
                "canonical_url": url,
                "source_id": note.get("source_id") or source.get("source_id"),
                "record_sha256": note.get("record_sha256"),
                "issuer": note.get("issuer_secondary") or note.get("issuer_primary"),
                "source_catalog": str(path.relative_to(root)),
                "priority": priority,
                "signals": signals,
                "review_status": "unverified_title_match" if title_match else "unverified_text_match",
            }
            if text_dir is not None:
                candidate["tariff_items"] = tariff_items
            candidates.append(candidate)

    candidates.sort(
        key=lambda item: (
            item["publication_date"], item["edition"], item["code"],
            item["canonical_url"],
        )
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "rule_version": RULE_VERSION,
        "status": "no_local_catalogs" if catalog_count == 0 else "scan_complete",
        "disclaimer": (
            "Title matches are review candidates only. An official publication "
            "may or may not alter a tariff, trade rule or legal validity. "
            "Verify the full official text and effective dates manually."
        ),
        "filters": {
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "limit": limit,
        },
        "coverage": {
            "local_catalogs_scanned": catalog_count,
            "notes_with_official_url_and_title": eligible_notes,
            "notes_missing_title": excluded_missing_title,
            "notes_rejected_nonofficial_url": excluded_invalid_url,
            "candidate_total": len(candidates),
            "results_truncated": len(candidates) > limit,
            **({"notes_with_text": notes_with_text} if text_dir is not None else {}),
        },
        "candidates": candidates[:limit],
    }


def parse_iso_date(value: str) -> date:
    """ArgumentParser type adapter, rejecting noncanonical ISO strings."""
    return _date(value)
