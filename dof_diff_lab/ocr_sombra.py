"""OCR en sombra de notas del DOF que solo existen como imagen.

Algunas notas no tienen texto en HTML ni versión en Word: dof.gob.mx dice que
"únicamente puede ser visualizado" en el PDF de la edición. Este script baja las
páginas de esas notas del visor de imágenes oficial y les pasa Tesseract.

Es solo para revisar: el resultado se guarda como artefacto del workflow, sin
subirlo al release ni al sitio, y cada registro dice que el texto no está
revisado. Uso: python -m dof_diff_lab.ocr_sombra AAAA-MM-DD:codigo ... --out f.jsonl
"""
from __future__ import annotations

import argparse
from datetime import date
from http.cookiejar import CookieJar
import json
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Callable
import time
from urllib.error import URLError
from urllib.request import HTTPCookieProcessor, HTTPSHandler, Request, build_opener

from .web_watch import _OfficialRedirectHandler, tls_context

VIEWER = "https://dof.gob.mx/nota_to_imagen_fs.php"
IMAGE = "https://dof.gob.mx/transfer.php"
MAX_PAGES = 120
_PAGE_LINK = re.compile(r"cod_diario=(\d+)&(?:amp;)?pagina=(\d+)")

Fetch = Callable[[str], bytes]


def viewer_page(html: str) -> tuple[str, int]:
    """Edición (cod_diario) y página que muestra el visor: la que queda entre
    los enlaces «anterior» y «siguiente»."""
    links = sorted({(d, int(p)) for d, p in _PAGE_LINK.findall(html)}, key=lambda x: x[1])
    if len(links) < 2 or links[0][0] != links[-1][0]:
        raise ValueError("el visor no trae enlaces de página reconocibles")
    return links[0][0], links[0][1] + 1


def page_range(start: int, next_start: int | None) -> range:
    """Páginas de la nota: desde la suya hasta donde empieza la siguiente
    (incluida, porque pueden compartir página). Con tope por seguridad."""
    end = start if next_start is None or next_start < start else next_start
    return range(start, min(end, start + MAX_PAGES - 1) + 1)


def session_fetch() -> Fetch:
    """El visor guarda la página pedida en la sesión y transfer.php entrega su
    imagen, así que todas las peticiones comparten cookies."""
    opener = build_opener(
        HTTPSHandler(context=tls_context()), _OfficialRedirectHandler(), HTTPCookieProcessor(CookieJar())
    ).open

    def fetch(url: str) -> bytes:
        # Solo URL armadas aquí, siempre de dof.gob.mx. Accept incluye imágenes:
        # transfer.php entrega la página como imagen.
        request = Request(url, headers={"Accept": "text/html, image/*;q=0.9, */*;q=0.8",
                                        "User-Agent": "dof-diff-lab-ocr-sombra/1.0"})
        for attempt in range(3):
            try:
                with opener(request, timeout=60) as response:
                    return response.read(30_000_000)
            except (URLError, TimeoutError, OSError):
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        raise AssertionError("unreachable")

    return fetch


def _tesseract(image: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".img") as f:
        f.write(image)
        f.flush()
        out = subprocess.run(["tesseract", f.name, "stdout", "-l", "spa"], capture_output=True, check=True)
    return out.stdout.decode("utf-8", "replace")


def ocr_note(day: date, code: str, fetch: Fetch, ocr: Callable[[bytes], str] = _tesseract) -> dict[str, object]:
    stamp = day.strftime("%d/%m/%Y")
    edition, start = viewer_page(fetch(f"{VIEWER}?codnota={code}&fecha={stamp}").decode("latin-1"))
    try:
        next_edition, next_start = viewer_page(fetch(f"{VIEWER}?codnota={int(code) + 1}&fecha={stamp}").decode("latin-1"))
    except ValueError:
        next_edition, next_start = edition, None
    pages = page_range(start, next_start if next_edition == edition else None)
    texts = []
    for page in pages:
        fetch(f"{VIEWER}?cod_diario={edition}&pagina={page}&seccion=0")
        texts.append(ocr(fetch(IMAGE)))
    return {
        "code": code,
        "publication_date": day.isoformat(),
        "url": f"https://dof.gob.mx/nota_detalle.php?codigo={code}&fecha={stamp}",
        "pages": [pages.start, pages.stop - 1],
        "method": "ocr_tesseract_spa",
        "reviewed": False,
        "note": "Texto leído por OCR de la imagen oficial; puede incluir parte de la nota siguiente y tener errores. No usar sin cotejar.",
        "text": "\n\f\n".join(texts),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OCR en sombra de notas del DOF que solo existen como imagen.")
    parser.add_argument("notes", nargs="+", help="AAAA-MM-DD:codigo")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    fetch = session_fetch()
    with args.out.open("w", encoding="utf-8") as out:
        for item in args.notes:
            day, code = item.split(":", 1)
            record = ocr_note(date.fromisoformat(day), code, fetch)
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            print(f"{code}: páginas {record['pages'][0]}-{record['pages'][1]}, {len(record['text'])} caracteres")
            # Muestra en el registro de la corrida, para revisar la calidad sin bajar el artefacto.
            print("  muestra: " + " ".join(str(record["text"]).split())[:600])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
