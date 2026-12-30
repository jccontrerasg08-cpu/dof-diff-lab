from __future__ import annotations

from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dof_diff_lab.ocr_sombra import IMAGE, MAX_PAGES, ocr_note, page_range, viewer_page

# Enlaces como los del visor real (nota 5783844, DOF 01-04-2026, página 8).
VIEWER_8 = '<a href="nota_to_imagen_fs.php?cod_diario=326406&pagina=7&seccion=0">anterior</a>' \
           '<a href="nota_to_imagen_fs.php?cod_diario=326406&pagina=9&seccion=0">siguiente</a>'
VIEWER_82 = VIEWER_8.replace("pagina=7", "pagina=81").replace("pagina=9", "pagina=83")


def main() -> None:
    assert viewer_page(VIEWER_8) == ("326406", 8)
    try:
        viewer_page("<html>sin enlaces</html>")
    except ValueError:
        pass
    else:
        raise AssertionError("sin enlaces debe fallar")

    # La nota va de su página a la página donde empieza la siguiente.
    assert list(page_range(8, 82)) == list(range(8, 83))
    assert list(page_range(41, 41)) == [41]
    assert list(page_range(41, None)) == [41]
    assert len(page_range(1, 10_000)) == MAX_PAGES

    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        if "codnota=5791981" in url:
            return VIEWER_8.replace("326406", "328165").replace("pagina=7", "pagina=40").replace("pagina=9", "pagina=42").encode()
        if "codnota=5791982" in url:
            return VIEWER_8.replace("326406", "328165").replace("pagina=7", "pagina=40").replace("pagina=9", "pagina=42").encode()
        return b"img" if url == IMAGE else b""

    record = ocr_note(date(2026, 6, 29), "5791981", fetch, ocr=lambda b: "TEXTO " + b.decode())
    assert record["pages"] == [41, 41], record
    assert record["text"] == "TEXTO img"
    assert record["reviewed"] is False and record["method"] == "ocr_tesseract_spa"
    assert "cod_diario=328165&pagina=41" in calls[2] and calls[3] == IMAGE, calls

    workflow = (ROOT / ".github" / "workflows" / "ocr-sombra.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch" in workflow and "contents: read" in workflow
    assert "upload-artifact" in workflow
    # Solo sube al release si se pide; nunca toca el sitio.
    upload = workflow.split("Subir al release del mes", 1)[1]
    assert "if: ${{ inputs.publicar }}" in upload and "default: false" in workflow
    assert workflow.count("gh release upload") == 1 and "pages" not in workflow.lower()
    print("ocr_sombra OK")


if __name__ == "__main__":
    main()
