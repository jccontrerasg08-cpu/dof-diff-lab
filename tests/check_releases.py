"""Pruebas de .github/scripts/releases.sh con un `gh` falso.

El historial falló varias veces por respuestas 500 de la API de GitHub al crear
un release o subir y bajar assets. Aquí se revisa que cada llamada se reintente,
que un fallo persistente regrese error sin abortar, y que el índice del mes nunca
se rehaga desde cero si no se pudo bajar.
"""
from __future__ import annotations

import gzip
import json
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPERS = ROOT / ".github" / "scripts" / "releases.sh"

# `gh` falso: registra cada llamada y falla según FALLA_<subcomando>=N (las
# primeras N llamadas de ese subcomando responden 500). El estado vive en $GH_STATE.
FAKE_GH = r'''#!/usr/bin/env bash
set -u
state="$GH_STATE"
echo "$*" >> "$state/calls.log"
key="$1-$2"; key="${key//-/_}"
count_file="$state/count_$key"
n=$(( $(cat "$count_file" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$count_file"
var="FALLA_$key"; limit="${!var:-0}"
if (( n <= limit )); then echo "HTTP 500" >&2; exit 1; fi
case "$1 $2" in
  "release view")
    [[ -d "$state/release" ]] || { echo "release not found" >&2; exit 1; }
    if [[ "$*" == *"--json assets"* ]]; then ls "$state/release"; fi ;;
  "release create") mkdir -p "$state/release" ;;
  "release upload") cp "$4" "$state/release/" ;;
  "release download") cp "$state/release/$5" "$7/" ;;
esac
'''


def run(script: str, state: Path, **fallas: int) -> subprocess.CompletedProcess:
    bin_dir = state / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GH_STATE": str(state),
           "REINTENTO_ESPERAS": "0 0 0", "PYTHONPATH": str(ROOT)}
    env.update({f"FALLA_{k}": str(v) for k, v in fallas.items()})
    return subprocess.run(["bash", "-c", f"set -e -o pipefail; source {HELPERS}; {script}"],
                          cwd=state, env=env, capture_output=True, text=True)


def write_day(work: Path, day: str, codes: list[str]) -> None:
    (work / "tmp" / "texto").mkdir(parents=True, exist_ok=True)
    with gzip.open(work / "tmp" / "texto" / f"{day}.jsonl.gz", "wt", encoding="utf-8") as out:
        for code in codes:
            out.write(json.dumps({"publication_date": day, "code": code, "text": "x"}) + "\n")


def index_codes(path: Path) -> list[str]:
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        return [json.loads(line)["code"] for line in lines if line.strip()]


def calls(state: Path, prefix: str) -> int:
    log = state / "calls.log"
    return sum(line.startswith(prefix) for line in log.read_text().splitlines()) if log.exists() else 0


def main() -> None:
    # 1. Un 500 al subir se reintenta y la subida termina bien.
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        (state / "release").mkdir()
        (state / "a.txt").write_text("a")
        result = run('subir texto-2025-07 a.txt', state, release_upload=2)
        assert result.returncode == 0, result.stderr
        assert calls(state, "release upload") == 3

    # 2. Si siempre falla, regresa error después de 4 intentos (sin colgarse).
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        (state / "a.txt").write_text("a")
        result = run('subir texto-2025-07 a.txt || echo marcado', state, release_upload=99)
        assert result.returncode == 0 and "marcado" in result.stdout, result
        assert calls(state, "release upload") == 4

    # 3. El caso del 2-ene-2027: `release create` responde 500 y el día se
    #    publica en el siguiente intento.
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        write_day(state, "2025-06-30", ["1", "2"])
        result = run('publicar_dia 2025-06-30 --latest=false', state, release_create=1)
        assert result.returncode == 0, result.stderr
        assert (state / "release" / "2025-06-30.jsonl.gz").exists()
        assert index_codes(state / "release" / "2025-06.indice.jsonl.gz") == ["1", "2"]

    # 4. Si no se puede bajar el índice del mes, el día falla y el índice que ya
    #    estaba arriba no se reemplaza por uno con solo ese día.
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        write_day(state, "2025-06-29", ["a", "b", "c"])
        assert run('publicar_dia 2025-06-29', state).returncode == 0
        (state / "tmp" / "texto" / "2025-06.indice.jsonl.gz").unlink()
        write_day(state, "2025-06-30", ["d"])
        result = run('publicar_dia 2025-06-30 || echo marcado', state, release_download=99)
        assert "marcado" in result.stdout, result
        assert index_codes(state / "release" / "2025-06.indice.jsonl.gz") == ["a", "b", "c"]
        assert not (state / "tmp" / "texto" / "2025-06.indice.jsonl.gz").exists()
        # En el reintento (sin fallas) el índice conserva los días previos.
        result = run('publicar_dia 2025-06-30', state)
        assert result.returncode == 0, result.stderr
        assert index_codes(state / "release" / "2025-06.indice.jsonl.gz") == ["a", "b", "c", "d"]

    # 5. Un mes nuevo sin índice arriba empieza uno nuevo (no es un error).
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        write_day(state, "2025-05-02", ["x"])
        assert run('publicar_dia 2025-05-02', state).returncode == 0
        assert index_codes(state / "release" / "2025-05.indice.jsonl.gz") == ["x"]

    print("releases.sh: reintentos e índice del mes OK")


if __name__ == "__main__":
    main()
