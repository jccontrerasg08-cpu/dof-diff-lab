"""Segunda lectura con Gemini: sugerencias marcadas, nunca datos oficiales.

Lee el archivo de texto de un día (AAAA-MM-DD.jsonl.gz) y el texto sacado de
los Word de las notas sin HTML (AAAA-MM-DD.word.jsonl.gz, si existe; sin los Word de sección,
que repiten notas) y, para pocas notas,
le pide a Gemini, en una sola consulta: el tema de la nota (se usa solo si las
reglas dijeron «other»), las fracciones que cita, un resumen corto y los cambios
de arancel que hace. Los cambios solo se guardan si su fracción y sus tasas
aparecen tal cual en el texto.
Escribe AAAA-MM-DD.revision-ia.json con lo que Gemini sugiere y en qué difiere
de la captura. No cambia el archivo del día, ni el texto, ni las etiquetas: es
una lista para que una persona revise.

Sin GEMINI_API_KEY no hace nada. Usa el plan gratis de la API de Gemini: el
tope de notas por día (MAX_NOTES) lo mantiene muy por debajo de sus límites.
"""
from __future__ import annotations

import argparse
from datetime import date
import gzip
import json
import os
from pathlib import Path
import sys
import time
from typing import Callable
import urllib.error
import urllib.request


MAX_NOTES = 60
MAX_CHARS = 30_000  # texto enviado por nota; las fracciones de una lista larga van al principio
DEFAULT_MODEL = "gemini-3.5-flash-lite"
TOPICS = ("administrative_calendar", "administrative_organization", "data_protection", "electoral", "energy",
          "environment", "financial", "fiscal", "foreign_affairs", "gender", "health", "intellectual_property",
          "intergovernmental", "judicial", "labor", "land", "public_integrity", "public_procurement",
          "religious_affairs", "standards", "trade", "transport", "other")
PROMPT = (
    "Eres un verificador de capturas del Diario Oficial de la Federación de México. Responde solo JSON con estas "
    "claves: \"topic\" (una de: {topics}); \"tariff_items\" (lista de fracciones arancelarias de 8 dígitos con "
    "formato 0000.00.00 que el texto cita; lista vacía si no cita ninguna); \"summary\" (qué hace la nota, en "
    "una o dos oraciones en español, sin opinar); y \"changes\" (lista de cambios de arancel que la nota hace, "
    "cada uno con \"tariff_item\", \"before\" y \"after\" copiados tal cual del texto, y \"effective\" si el texto "
    "da la fecha de entrada en vigor; lista vacía si no cambia aranceles). No inventes fracciones, tasas ni "
    "fechas: copia solo lo que está en el texto.\n\n"
    "Título: {title}\n\nTexto:\n{text}"
)
MAX_SUMMARY = 400
# El plan gratis limita las consultas por minuto: se espera entre notas y se
# reintenta un 429 o un 503 con espera creciente.
PAUSE_SECONDS = 5
RETRY_WAITS = (15, 30, 60)

Ask = Callable[[str], dict]


def _topic(note: dict) -> str | None:
    return next((t["value"] for t in note.get("tags", []) if t.get("name") == "topic"), None)


def _section(record: dict) -> bool:
    """El Word de toda una sección del índice (sin título): repite notas que ya tienen texto, no se revisa."""
    return record.get("kind") == "seccion" or not record.get("title")


def pick(notes: list[dict], limit: int = MAX_NOTES) -> list[dict]:
    """Primero las notas que citan fracciones, luego las de tema «other» o sin tema (las del Word)."""
    with_items = [n for n in notes if n.get("tariff_items")]
    other = [n for n in notes if _topic(n) in ("other", None) and not n.get("tariff_items")]
    return (with_items + other)[:limit]


def gemini(api_key: str, model: str = DEFAULT_MODEL, sleep: Callable[[float], None] = time.sleep) -> Ask:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def ask(prompt: str) -> dict:
        body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                           "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}).encode()
        request = urllib.request.Request(url, body, {"Content-Type": "application/json", "x-goog-api-key": api_key})
        for wait in (*RETRY_WAITS, None):
            try:
                with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - URL fija de la API de Gemini
                    reply = json.load(response)
                break
            except urllib.error.HTTPError as exc:
                if exc.code not in (429, 503) or wait is None:
                    raise
                sleep(wait)
        return json.loads(reply["candidates"][0]["content"]["parts"][0]["text"])

    return ask


def review(notes: list[dict], ask: Ask, pause: float = 0, sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    rows = []
    for index, note in enumerate(pick(notes)):
        if index and pause:
            sleep(pause)
        prompt = PROMPT.format(topics=", ".join(TOPICS), title=note.get("title") or "", text=note["text"][:MAX_CHARS])
        try:
            answer = ask(prompt)
        except Exception as exc:  # una respuesta rara o un límite de la API no detienen el día
            rows.append({"code": note["code"], "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            continue
        row: dict = {"code": note["code"], "title": note.get("title"),
                     **({"source": note["source"]} if note.get("source") else {})}
        topic = answer.get("topic")
        if _topic(note) in ("other", None) and topic in TOPICS and topic != "other":
            row["suggested_topic"] = topic
        if note.get("tariff_items"):
            ours = set(note["tariff_items"])
            theirs = {i for i in answer.get("tariff_items") or [] if isinstance(i, str)}
            # Solo se comparan fracciones que de verdad aparecen en el texto: lo
            # que Gemini cite y no esté en el texto se descarta como invento.
            theirs = {i for i in theirs if i in note["text"]}
            if ours - theirs or theirs - ours:
                row["tariff_items_only_in_capture"] = sorted(ours - theirs)
                row["tariff_items_only_in_ai"] = sorted(theirs - ours)
        summary = answer.get("summary")
        if isinstance(summary, str) and summary.strip():
            row["ai_summary"] = " ".join(summary.split())[:MAX_SUMMARY]
        changes = _verified_changes(answer.get("changes"), note["text"])
        if changes:
            row["ai_changes"] = changes
        if len(row) > 2 + bool(note.get("source")):
            rows.append(row)
    return rows


def _verified_changes(changes: object, text: str) -> list[dict]:
    """Solo los cambios cuya fracción y tasas aparecen literalmente en el texto: lo demás se descarta."""
    kept = []
    for change in changes if isinstance(changes, list) else []:
        if not isinstance(change, dict):
            continue
        values = [change.get(k) for k in ("tariff_item", "before", "after")]
        if all(isinstance(v, str) and v.strip() and v.strip() in text for v in values):
            effective = change.get("effective")
            kept.append({"tariff_item": values[0].strip(), "before": values[1].strip(), "after": values[2].strip(),
                         **({"effective": effective.strip()} if isinstance(effective, str) and effective.strip() in text else {})})
    return kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Segunda lectura con Gemini (sugerencias para revisión humana).")
    parser.add_argument("--date", required=True, type=date.fromisoformat)
    parser.add_argument("--input", type=Path, default=Path("tmp/texto"))
    args = parser.parse_args(argv)
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        print("Sin GEMINI_API_KEY: no se hace la segunda lectura con IA.")
        return 0
    day = args.input / f"{args.date.isoformat()}.jsonl.gz"
    if not day.exists():
        print(f"No hay {day}.")
        return 0
    notes = [json.loads(line) for line in gzip.open(day, "rt", encoding="utf-8") if line.strip()]
    word = args.input / f"{args.date.isoformat()}.word.jsonl.gz"
    if word.exists():
        seen = {str(n.get("code")) for n in notes}
        notes += [{**record, "source": "word"} for record in
                  (json.loads(line) for line in gzip.open(word, "rt", encoding="utf-8") if line.strip())
                  if not _section(record) and str(record.get("code")) not in seen]
    rows = review(notes, gemini(key, os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL), pause=PAUSE_SECONDS)
    out = args.input / f"{args.date.isoformat()}.revision-ia.json"
    out.write_text(json.dumps({"model": os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
                               "aviso": "Sugerencias de IA para revisión humana; no son datos oficiales.",
                               "notas": rows}, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(rows)} notas con sugerencias en {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
