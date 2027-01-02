from __future__ import annotations

from datetime import date
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dof_diff_lab.backfill import missing_dates


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for day in ("2026-08-18", "2026-08-20"):
            (root / "data" / "manifests" / day).mkdir(parents=True)
        found = missing_dates(root, date(2026, 8, 16), date(2026, 8, 21), limit=10)
        assert found == [date(2026, 8, 19), date(2026, 8, 17), date(2026, 8, 16)], found
        assert missing_dates(root, date(2026, 8, 16), date(2026, 8, 21), limit=1) == [date(2026, 8, 19)]
        assert missing_dates(root, date(2026, 8, 20), date(2026, 8, 21), limit=5) == []

        # Un día con notas y sin texto en el release sigue pendiente; un día sin
        # edición (0 notas) no necesita texto.
        (root / "data" / "manifests" / "2026-08-20" / "matutina.json").write_text('{"note_count": 3, "source": {"source_id": "sidof"}}', encoding="utf-8")
        (root / "data" / "manifests" / "2026-08-18" / "matutina.json").write_text('{"note_count": 0, "source": {"source_id": "sidof+dof_index"}}', encoding="utf-8")
        assert missing_dates(root, date(2026, 8, 18), date(2026, 8, 21), limit=5) == [date(2026, 8, 20), date(2026, 8, 19)]
        have = frozenset({"2026-08-20"})
        assert missing_dates(root, date(2026, 8, 18), date(2026, 8, 21), limit=5, have_text=have) == [date(2026, 8, 19)]

        # Un día capturado solo del índice HTML (sin SIDOF) se vuelve a capturar.
        (root / "data" / "manifests" / "2026-08-20" / "matutina.json").write_text(
            '{"note_count": 3, "source": {"index_url": "https://dof.gob.mx/index_113.php"}}', encoding="utf-8")
        assert missing_dates(root, date(2026, 8, 20), date(2026, 8, 21), limit=5, have_text=have) == [date(2026, 8, 20)]
        (root / "data" / "manifests" / "2026-08-20" / "matutina.json").write_text(
            '{"note_count": 3, "source": {"source_id": "sidof"}}', encoding="utf-8")
        assert missing_dates(root, date(2026, 8, 20), date(2026, 8, 21), limit=5, have_text=have) == []

        # Antes de git_start solo cuenta el archivo de texto del release.
        old = missing_dates(root, date(2019, 12, 30), date(2020, 1, 2), limit=5,
                            have_text=frozenset({"2019-12-31"}), git_start=date(2025, 1, 1))
        assert old == [date(2020, 1, 1), date(2019, 12, 30)], old

        # Sin fechas sin texto, el cupo va a días con texto pero sin índice
        # sin-texto (capturados antes del Word), del más reciente al más viejo.
        text = frozenset({"2019-12-30", "2019-12-31", "2020-01-01"})
        word = missing_dates(root, date(2019, 12, 30), date(2020, 1, 2), limit=5, have_text=text,
                             git_start=date(2025, 1, 1), have_index=frozenset({"2019-12-31"}))
        assert word == [date(2020, 1, 1), date(2019, 12, 30)], word
        # Primero lo que no tiene texto; el Word solo con el cupo que sobra.
        mixed = missing_dates(root, date(2019, 12, 30), date(2020, 1, 2), limit=2,
                              have_text=frozenset({"2019-12-31", "2019-12-30"}), git_start=date(2025, 1, 1),
                              have_index=frozenset())
        assert mixed == [date(2020, 1, 1), date(2019, 12, 31)], mixed
        # Desde git_start, un día con texto y sin índice va en su turno, antes que
        # un día más viejo sin capturar: no espera a que termine el historial.
        (root / "data" / "manifests" / "2026-08-19").mkdir(parents=True)
        (root / "data" / "manifests" / "2026-08-19" / "matutina.json").write_text(
            '{"note_count": 5, "source": {"source_id": "sidof"}}', encoding="utf-8")
        recent = missing_dates(root, date(2026, 8, 16), date(2026, 8, 21), limit=1,
                               have_text=frozenset({"2026-08-20", "2026-08-19"}), git_start=date(2025, 1, 1),
                               have_index=frozenset({"2026-08-20"}))
        assert recent == [date(2026, 8, 19)], recent

    workflow = (ROOT / ".github" / "workflows" / "historial.yml").read_text(encoding="utf-8")
    assert "git add -- data/normalized data/manifests" in workflow
    assert "data/state" not in workflow.split("git add", 1)[1].split("\n", 1)[0]
    assert "site" not in workflow.split("git add", 1)[1].split("\n", 1)[0]
    assert "group: dof-monitor-publication" in workflow
    assert "--have-text tmp/have-text.txt" in workflow
    assert "START: ${{ inputs.start || '2020-01-01' }}" in workflow and "GIT_START: '2025-01-01'" in workflow
    assert "--mark-empty" in workflow
    # Un 500 de GitHub marca la fecha para reintento; no aborta la corrida.
    assert "source .github/scripts/releases.sh" in workflow
    assert 'publicar_dia "$day" --latest=false || { retry+=("$day"); continue; }' in workflow
    assert "reintentar listar_texto" in workflow
    assert "gh release create" not in workflow and "gh release download" not in workflow
    assert "exit 1" in workflow.rsplit("Avisar si alguna fecha", 1)[1]
    import re
    refs = re.findall(r"uses:\s*[^@\s]+@([^\s]+)", workflow)
    assert refs and all(re.fullmatch(r"[0-9a-f]{40}", ref) for ref in refs), refs


if __name__ == "__main__":
    main()
