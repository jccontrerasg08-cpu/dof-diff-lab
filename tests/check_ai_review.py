from __future__ import annotations

from datetime import date
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dof_diff_lab import ai_review
from dof_diff_lab.ai_review import pick, review


def note(code, text, items=(), topic="trade"):
    return {"code": code, "title": f"Nota {code}", "text": text, "tariff_items": list(items),
            "tags": [{"name": "topic", "value": topic}]}


def main() -> None:
    notes = [note("1", "Se modifica la 0101.21.01 y la 0201.10.01.", ["0101.21.01", "0201.10.01"]),
             note("2", "Aviso de licitación de obra.", topic="other"),
             note("3", "Acuerdo de salud.", topic="health")]
    # Primero las que citan fracciones, luego las de tema «other»; nunca las demás.
    assert [n["code"] for n in pick(notes)] == ["1", "2"]
    assert [n["code"] for n in pick(notes, limit=1)] == ["1"]

    answers = {
        "Nota 1": {"topic": "trade", "tariff_items": ["0101.21.01", "9999.99.99"]},  # 9999 no está en el texto
        "Nota 2": {"topic": "public_procurement", "tariff_items": []},
    }
    ask = lambda prompt: next(a for t, a in answers.items() if t in prompt)
    rows = review(notes, ask)
    assert rows == [
        {"code": "1", "title": "Nota 1", "tariff_items_only_in_capture": ["0201.10.01"], "tariff_items_only_in_ai": []},
        {"code": "2", "title": "Nota 2", "suggested_topic": "public_procurement"},
    ], rows
    # Si Gemini coincide, no hay fila; un tema fuera de la lista se ignora; un error queda anotado.
    assert review([notes[0]], lambda p: {"topic": "trade", "tariff_items": ["0101.21.01", "0201.10.01"]}) == []
    assert review([notes[1]], lambda p: {"topic": "inventado", "tariff_items": []}) == []
    def boom(prompt):
        raise TimeoutError
    assert review([notes[1]], boom) == [{"code": "2", "error": "TimeoutError: "}]

    # Resumen y cambios de arancel: solo se guardan cambios cuya fracción y tasas están en el texto.
    decree = note("4", "Se modifica la fracción 0101.21.01 de Exento a 10%, a partir del 1 de enero de 2027.", ["0101.21.01"])
    answer = {"topic": "trade", "tariff_items": ["0101.21.01"], "summary": "  Sube el arancel   del caballo. ",
              "changes": [{"tariff_item": "0101.21.01", "before": "Exento", "after": "10%", "effective": "1 de enero de 2027"},
                          {"tariff_item": "0101.21.01", "before": "5%", "after": "10%"},  # 5% no está en el texto
                          "basura"]}
    assert review([decree], lambda p: answer) == [{
        "code": "4", "title": "Nota 4", "ai_summary": "Sube el arancel del caballo.",
        "ai_changes": [{"tariff_item": "0101.21.01", "before": "Exento", "after": "10%", "effective": "1 de enero de 2027"}],
    }]

    # Pausa entre notas (no antes de la primera).
    waits: list[float] = []
    review(notes, lambda p: {"topic": "trade"}, pause=5, sleep=waits.append)
    assert waits == [5], waits

    # Un 429 o un 503 se reintenta con espera; otro error HTTP o el último intento se rinden.
    import io
    import urllib.error
    from unittest import mock
    ok = io.BytesIO(json.dumps({"candidates": [{"content": {"parts": [{"text": json.dumps({"topic": "trade"})}]}}]}).encode())
    def err(code):
        return urllib.error.HTTPError("u", code, "x", {}, None)
    slept: list[float] = []
    ask_g = ai_review.gemini("k", sleep=slept.append)
    with mock.patch("urllib.request.urlopen", side_effect=[err(429), err(503), ok]):
        assert ask_g("hola") == {"topic": "trade"}
    assert slept == [15, 30], slept
    with mock.patch("urllib.request.urlopen", side_effect=[err(400)]):
        try:
            ask_g("hola")
            raise AssertionError("debió fallar")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
    with mock.patch("urllib.request.urlopen", side_effect=[err(429)] * 4):
        try:
            ask_g("hola")
            raise AssertionError("debió fallar")
        except urllib.error.HTTPError as exc:
            assert exc.code == 429

    # Sin clave no hace nada ni escribe archivo; con clave escribe el archivo de revisión.
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with gzip.open(folder / "2026-12-22.jsonl.gz", "wt", encoding="utf-8") as out:
            for n in notes:
                out.write(json.dumps(n) + "\n")
        os.environ.pop("GEMINI_API_KEY", None)
        assert ai_review.main(["--date", "2026-12-22", "--input", tmp]) == 0
        assert not (folder / "2026-12-22.revision-ia.json").exists()
        real = ai_review.gemini
        ai_review.gemini = lambda key, model: ask
        ai_review.PAUSE_SECONDS = 0
        os.environ["GEMINI_API_KEY"] = "x"
        try:
            assert ai_review.main(["--date", "2026-12-22", "--input", tmp]) == 0
        finally:
            ai_review.gemini = real
            os.environ.pop("GEMINI_API_KEY")
        data = json.loads((folder / "2026-12-22.revision-ia.json").read_text(encoding="utf-8"))
        assert data["notas"] == rows and "no son datos oficiales" in data["aviso"]

        # Las notas que solo tienen texto en el Word (sin tema, sin título) también se revisan,
        # marcadas con su fuente, y antes que ellas van las que citan fracciones.
        word = {"code": "9", "title": "Edicto del juzgado primero", "text": "Edicto del juzgado primero.", "tariff_items": [], "publication_date": "2026-12-22"}
        # El Word de una sección (sin título) y el Word de una nota que ya está en el día no se revisan.
        section = {"code": "8", "title": None, "kind": "seccion", "text": "Toda la sección.", "tariff_items": []}
        repeated = {"code": "2", "title": "Nota 2", "text": "Aviso de licitación de obra, versión Word.", "tariff_items": []}
        with gzip.open(folder / "2026-12-22.word.jsonl.gz", "wt", encoding="utf-8") as out:
            for record in (word, section, repeated):
                out.write(json.dumps(record) + "\n")
        assert [n["code"] for n in pick(notes + [word])] == ["1", "2", "9"]
        seen = []
        def ask_word(prompt):
            seen.append(prompt)
            return {"topic": "judicial", "tariff_items": [], "summary": "Edicto.", "changes": []}
        ai_review.gemini = lambda key, model: ask_word
        os.environ["GEMINI_API_KEY"] = "x"
        try:
            assert ai_review.main(["--date", "2026-12-22", "--input", tmp]) == 0
        finally:
            ai_review.gemini = real
            os.environ.pop("GEMINI_API_KEY")
        data = json.loads((folder / "2026-12-22.revision-ia.json").read_text(encoding="utf-8"))
        by_code = {r["code"]: r for r in data["notas"]}
        assert by_code["9"] == {"code": "9", "title": "Edicto del juzgado primero", "source": "word", "suggested_topic": "judicial", "ai_summary": "Edicto."}
        assert "8" not in by_code and by_code["2"].get("source") is None
        assert "source" not in by_code["2"] and len(seen) == 3


if __name__ == "__main__":
    main()
