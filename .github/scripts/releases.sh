# Ayudas para subir el texto del DOF a los releases mensuales (texto-AAAA-MM).
# Se cargan con `source` desde dof-monitor.yml e historial.yml.
#
# La API de GitHub responde 500 a ratos (crear un release, subir o bajar un
# asset). Cada llamada se reintenta; si aun así falla, la función regresa error
# para que la corrida marque ese día y siga con los demás, en vez de abortar y
# perder lo que ya recuperó.

# Esperas entre intentos, en segundos (las pruebas las ponen en 0).
REINTENTO_ESPERAS="${REINTENTO_ESPERAS:-15 30 60}"

reintentar() {
  local wait
  "$@" && return 0
  for wait in $REINTENTO_ESPERAS; do
    sleep "$wait"
    "$@" && return 0
  done
  return 1
}

subir() { reintentar gh release upload "$@" --clobber; }

# Si `create` respondió 500 pero sí creó el release, el siguiente intento lo ve.
_crear_release() { gh release view "$1" >/dev/null 2>&1 || gh release create "$@"; }
asegurar_release() { reintentar _crear_release "$@"; }

# Baja el índice del mes solo si existe en el release. Si la API falla, regresa
# error: nunca se rehace el índice desde cero, porque al subirlo con --clobber
# borraría los demás días del mes.
_bajar_indice() {
  local names
  names="$(gh release view "$1" --json assets --jq '.assets[].name')" || return 1
  grep -qx "$2" <<<"$names" || return 0
  gh release download "$1" -p "$2" -D "$3" --clobber || { rm -f "$3/$2"; return 1; }
}
bajar_indice() { reintentar _bajar_indice "$@"; }

# publicar_dia DIA [opciones extra de `gh release create`]
# Sube el texto del día (ya en tmp/texto), actualiza el índice del mes y sube
# los archivos opcionales. Regresa error si algo no quedó arriba.
publicar_dia() {
  local day="$1"; shift
  local dir=tmp/texto tag="texto-${day:0:7}" extra
  local file="$dir/${day}.jsonl.gz" month_index="$dir/${day:0:7}.indice.jsonl.gz"
  asegurar_release "$tag" "$@" --title "Texto completo DOF ${day:0:7}" \
    --notes "Un archivo JSONL comprimido por día con el texto de cada nota, tomado de dof.gob.mx. Derivado técnico: la fuente oficial es la publicación en el DOF." || return 1
  subir "$tag" "$file" || return 1
  # Índice del mes sin texto ni tablas, para buscar en muchos días sin bajar cada uno.
  [[ -f "$month_index" ]] || bajar_indice "$tag" "${day:0:7}.indice.jsonl.gz" "$dir" || return 1
  python3 -m dof_diff_lab.month_index --index "$month_index" --day-file "$file" --date "$day" || return 1
  subir "$tag" "$month_index" || return 1
  # Notas sin texto completo, su versión en Word y el texto de esos Word.
  for extra in sin-texto.json word.zip word.jsonl.gz; do
    [[ -s "$dir/${day}.${extra}" ]] || continue
    subir "$tag" "$dir/${day}.${extra}" || return 1
  done
}
