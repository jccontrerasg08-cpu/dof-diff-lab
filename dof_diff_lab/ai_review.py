"""Segunda lectura con Gemini: sugerencias marcadas, nunca datos oficiales.

Lee el archivo de texto de un día (AAAA-MM-DD.jsonl.gz) y, para pocas notas,
le pide a Gemini dos cosas: el tema de la nota (solo si las reglas dijeron
«other») y las fracciones arancelarias que cita (solo si la nota trae alguna).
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
from typing import Callable
import urllib.request


MAX_NOTES = 40
MAX_CHARS = 30_000  # texto enviado por nota; las fracciones de una lista larga van al principio
DEFAULT_MODEL = "gemini-3.5-flash-lite"
TOPICS = ("administrative_calendar", "administrative_organization", "data_protection", "electoral", "energy",
          "environment", "financial", "fiscal", "foreign_affairs", "gender", "health", "intellectual_property",
          "intergovernmental", "judicial", "labor", "land", "public_integrity", "public_procurement",
          "religious_affairs", "standards", "trade", "transport", "other")
PROMPT = (
    "Eres un verificador de capturas del Diario Oficial de la Federación de México. Responde solo JSON con dos "
    "claves: \"topic\" (una de: {topics}) y \"tariff_items\" (lista de fracciones arancelarias de 8 dígitos con "
    "formato 0000.00.00 que el texto cita; lista vacía si no cita ninguna). No inventes fracciones.\n\n"
    "Título: {title}\n\nTexto:\n{text}"
)

Ask = Callable[[str], dict]


def _topic(note: dict) -> str | None:
    return next((t["value"] for t in note.get("tags", []) if t.get("name") == "topic"), None)


def pick(notes: list[dict], limit: int = MAX_NOTES) -> list[dict]:
    """Primero las notas que citan fracciones, luego las de tema «other»."""
    with_items = [n for n in notes if n.get("tariff_items")]
    other = [n for n in notes if _topic(n) == "other" and not n.get("tariff_items")]
    return (with_items + other)[:limit]


def gemini(api_key: str, model: str = DEFAULT_MODEL) -> Ask:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def ask(prompt: str) -> dict:
        body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                           "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}).encode()
        request = urllib.request.Request(url, body, {"Content-Type": "application/json", "x-goog-api-key": api_key})
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - URL fija de la API de Gemini
            reply = json.load(response)
        return json.loads(reply["candidates"][0]["content"]["parts"][0]["text"])

    return ask


def review(notes: list[dict], ask: Ask) -> list[dict]:
    rows = []
    for note in pick(notes):
        prompt = PROMPT.format(topics=", ".join(TOPICS), title=note.get("title") or "", text=note["text"][:MAX_CHARS])
        try:
            answer = ask(prompt)
        except Exception as exc:  # una respuesta rara o un límite de la API no detienen el día
            rows.append({"code": note["code"], "error": type(exc).__name__})
            continue
        row: dict = {"code": note["code"], "title": note.get("title")}
        topic = answer.get("topic")
        if _topic(note) == "other" and topic in TOPICS and topic != "other":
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
        if len(row) > 2:
            rows.append(row)
    return rows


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
    rows = review(notes, gemini(key, os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL))
    out = args.input / f"{args.date.isoformat()}.revision-ia.json"
    out.write_text(json.dumps({"model": os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL,
                               "aviso": "Sugerencias de IA para revisión humana; no son datos oficiales.",
                               "notas": rows}, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(rows)} notas con sugerencias en {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
