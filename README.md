# DOF Intelligence Lab

Monitor trazable y corpus consultable del **Diario Oficial de la Federación (DOF)** de México. Prefiere los datos abiertos estructurados de SIDOF, usa el índice HTML oficial del DOF como respaldo y contraste, conserva procedencia determinista (hashes, manifiestos, diffs) y publica una página estática de inspección.

> **No afiliación y uso responsable.** Este proyecto no está afiliado, patrocinado ni respaldado por el DOF ni por una autoridad pública. La fuente primaria siempre es la publicación oficial enlazada en `dof.gob.mx` o `sidof.segob.gob.mx`. Los catálogos, etiquetas, hashes y diffs son derivados técnicos: no determinan vigencia ni efectos jurídicos y no sustituyen la consulta oficial ni la asesoría profesional.

## Qué hace y por qué

| Pregunta | Respuesta |
|---|---|
| ¿Qué se publicó hoy? | Un catálogo normalizado por fecha y edición (matutina, vespertina, extraordinaria). |
| ¿Qué cambió respecto de la captura anterior? | Un diff determinista de altas, bajas y modificaciones. |
| ¿Puedo verificarlo? | Cada nota enlaza a la publicación oficial y lleva un hash SHA-256 de su registro. |
| ¿Puedo buscar? | Sí: índice local SQLite FTS5 reconstruible desde los catálogos. |
| ¿Dice qué ley está vigente? | No. Las etiquetas son coincidencias de reglas sobre títulos y metadatos. |

El entorno de ejecución usa solo la biblioteca estándar de Python: sin automatización de navegador, OCR, base vectorial ni SDK externo obligatorio.

## Cómo funciona

```text
SIDOF (JSON diario)  ──notas──▶  normalizar ediciones + procedencia
        │                              │
        │ no disponible o vacío        ├─▶ etiquetas por reglas, hashes SHA-256
        ▼                              ├─▶ data/normalized · manifests · diffs · state
Índice HTML del DOF                    ├─▶ site/index.html (página estática)
(respaldo y contraste)                 └─▶ corpus SQLite FTS5 (artefacto generado)
```

1. Consulta el JSON diario de SIDOF y normaliza las notas por edición.
2. Conserva metadatos oficiales, URL humanas, procedencia de la API, banderas de disponibilidad y hash por registro.
3. Si SIDOF falla o viene vacío, contrasta con el índice HTML oficial del DOF. Un día sin publicación confirmado por ambas fuentes queda como `no_edition`.
4. Escribe JSON normalizado, manifiestos, diffs y la página estática.
5. Reconstruye un corpus SQLite FTS5 para búsqueda léxica.
6. Opcionalmente usa Tavily solo para descubrir URL oficiales; nunca es fuente de verdad de la publicación.

## Inicio rápido

```bash
python3 -m dof_diff_lab sync --date 2026-08-29 --root .
python3 -m dof_diff_lab build --root . --database .tmp/dof-corpus.sqlite3
python3 -m dof_diff_lab search "comercio exterior" --database .tmp/dof-corpus.sqlite3
```

Descubrimiento opcional (requiere `TAVILY_API_KEY`):

```bash
export TAVILY_API_KEY="..."
python3 -m dof_diff_lab discover "DOF comercio exterior cambios recientes"
```

Analizador de respaldo, para diagnóstico:

```bash
python3 -m dof_diff_lab.monitor --date 2026-08-29 --root .
```

## Texto completo de las notas

Cada corrida del monitor baja también el texto de cada nota desde su página oficial en `dof.gob.mx` (solo el cuerpo, `div#DivDetalleNota`, sin el aviso legal del pie) y lo sube como `AAAA-MM-DD.jsonl.gz` al release mensual `texto-AAAA-MM`. El texto no se guarda en git para no inflar el repositorio. Cada línea trae código, fecha, edición, título, emisor, etiquetas con las reglas vigentes, URL oficial, texto, `text_sha256`, y las fracciones arancelarias (`tariff_items`) claves NOM (`noms`) y fechas de publicaciones anteriores del DOF (`cited_dof_dates`) que cita el texto. Cada corrida vuelve a bajar el día en curso y recupera sola cualquiera de los 6 días anteriores cuyo archivo falte en el release. Las notas publicadas solo como imagen no traen texto HTML: se reportan aparte y no cuentan como falla. Es un derivado técnico: la fuente oficial sigue siendo el DOF.

```bash
python3 -m dof_diff_lab.fulltext --date 2026-12-21 --root . --output tmp/texto
```

El workflow `historial.yml` completa cada día hasta 20 fechas pasadas (desde el 1 de enero de 2020; antes de 2025 solo sube el texto a los releases y no guarda metadatos en git): recupera las que no tienen manifiesto y sube el texto que falte, también el de los días capturados antes de que existiera el texto. Solo sube días completos, así que una nota que falla se reintenta en la siguiente corrida; solo guarda metadatos en git y no toca el estado del día ni el sitio. También vuelve a capturar con SIDOF los días que solo se pudieron leer del índice HTML. Campos, límites y cómo cargarlo: [`docs/dataset.md`](docs/dataset.md).

## Sitio publicado

`site/index.html` es **un solo archivo HTML autocontenido** generado de forma determinista (mismos datos, mismos bytes) por `dof_diff_lab/site.py`:

- Estado del día (`changed`, `no_change`, `no_edition`), fecha, tarjetas de resumen y gráficas de barras en CSS por tipo documental, tema y emisor. Los temas salen de reglas sobre el título (versión 1.5): fiscal, comercio exterior (incluye antidumping, cuotas compensatorias, reglas de origen, IMMEX y PROSEC), laboral, salud, ambiente, energía, financiero, compras públicas, datos personales, judicial, electoral, tierras, convenios entre gobiernos, normas, género, integridad pública, asuntos religiosos, transporte, propiedad intelectual (incluye denominaciones de origen), relaciones exteriores, organización administrativa y días inhábiles; si el título no da tema, se usa el emisor (por ejemplo, Hacienda → fiscal) con confianza `low`; lo demás queda como `other` (8 % de las notas capturadas hasta diciembre de 2026). Las señales `correction` (fe de erratas, notas aclaratorias) y `public_consultation` (proyectos abiertos a comentarios, con plazo para participar) ayudan a ver qué corrige algo anterior y dónde todavía se puede opinar. La señal `routine_publication` marca lo que sale igual casi todos los días (tipo de cambio, TIIE, INPC, UDI, CPP, estímulos a gasolinas): 19 % de las notas. La página las pone al final para que lo nuevo quede arriba, y sirve para quitar duplicados al entrenar modelos.
- Una tarjeta por nota con enlace al DOF oficial; la evidencia de cada regla va en un `<details>`.
- Filtro de texto y por tipo con JavaScript mínimo opcional: sin JS la página sigue completa.
- Modo claro y oscuro (`prefers-color-scheme`), adaptable desde 360 px, enlace de salto, foco visible y hoja de estilos de impresión.
- Sin fuentes, scripts, imágenes ni rastreadores externos; `noindex,nofollow`.
- Los avisos de no afiliación y fuente primaria permanecen visibles.

## Relación con arancel-mx

Los dos repositorios se complementan; ninguno publica lo que publica el otro.

| | dof-diff-lab | [arancel-mx](https://github.com/jccontrerasg08-cpu/arancel-mx) |
|---|---|---|
| Qué guarda | Todo el DOF: cada nota de cada día, con texto, etiquetas y referencias, de forma permanente. | La tarifa vigente LIGIE/NICO (tasas, unidades, vigencias), verificada y versionada. |
| Cómo vigila | Captura completa diaria y historial hacia atrás; el texto queda en releases. | Solo notas arancelarias de los últimos días, con revisión humana y artefactos de 7 días. |
| Qué aporta al otro | Pistas de notas que citan fracciones aunque su título no hable de aranceles, y el archivo durable del DOF. | La ficha oficial de cada fracción citada (`arancel-mx lookup 84713001`). |
| Qué no hace | No interpreta tasas ni declara vigencias. | No archiva notas que no son arancelarias. |

## Triaje de cambios comerciales

El comando `triage` es **sin conexión y de solo lectura**: busca términos arancelarios o de regulación comercial en los **títulos publicados** de los catálogos ya normalizados y, con `--text-dir`, también las notas cuyo **texto cita fracciones arancelarias** aunque su título no lo diga. Eso es lo que la vigilancia por título de `arancel-mx` no alcanza a ver. Sirve a investigadores y a proyectos como `arancel-mx` y `wiki-comercio-exterior-mx`; no es una fuente de leyes ni de aranceles automáticos.

```bash
python3 -m dof_diff_lab triage --root . --start 2026-11-01 --end 2026-11-10 --limit 100
# Con texto completo: baja los archivos del mes y pásalos con --text-dir
gh release download texto-2026-11 --dir tmp/texto
python3 -m dof_diff_lab triage --root . --start 2026-11-01 --end 2026-11-30 --text-dir tmp/texto
```

La respuesta incluye reglas coincidentes, evidencia textual exacta, enlace oficial, hash de la nota y diagnóstico de cobertura. Cero coincidencias locales **no** prueba que no haya cambios relevantes; `priority_review` significa coincidencia de palabra clave en el título, **no** importancia jurídica, vigencia ni cambio arancelario confirmado. Detalles y límites en [Contrato de trade watch](docs/trade-watch-contract.md).

## Estructura de datos

| Ruta | Contenido |
|---|---|
| `data/normalized/AAAA-MM-DD/<edición>.json` | registros canónicos para comparar e ingerir al corpus |
| `data/manifests/AAAA-MM-DD/<edición>.json` | procedencia, versiones de analizador/esquema y hashes |
| `data/diffs/AAAA-MM-DD[-edición].md` | cambios legibles y deterministas |
| `data/state/latest.json` | último estado operativo |
| `site/index.html` | vista estática de inspección con enlaces a la fuente |
| `.tmp/dof-corpus.sqlite3` | base de búsqueda local generada; Actions la publica como `tmp/dof-corpus.sqlite3` dentro del artefacto de la corrida |

## Automatización

GitHub Actions consulta la fecha de publicación mexicana a las **16:17, 22:17 y 03:17 UTC**. La corrida de las 03:17 UTC resuelve la fecha en `America/Mexico_City` para evitar consultar el día siguiente por error y dar otra ventana a ediciones vespertinas o extraordinarias.

El flujo sincroniza las fuentes oficiales, construye el corpus, sube derivados verificados, confirma solo los cambios en `data/` y `site/`, y despliega el sitio estático solo si cambió el HTML publicado. Las acciones están fijadas por SHA de commit y los trabajos usan permisos mínimos. Pages reintenta hasta tres veces con esperas acotadas (15 y 30 segundos); si GitHub sigue rechazando el artefacto, el job falla explícitamente.

### Monitoreo complementario de portales

El workflow `web-watch.yml` revisa cada seis horas páginas oficiales de SNICE, el feed RSS de ANAM, los enlaces del índice anual del SAT relacionados con RGCE (incluido su Anexo 22), NICO o clasificación arancelaria (siguiendo su redirección oficial), documentos RGCE/Anexo 22 y la portada de VUCEM. Guarda hashes, enlaces oficiales, listados observados y diffs en `data/web-watch/`; no ingiere contenido a `data/normalized/`, no descarga PDFs al repositorio ni emite conclusiones legales. El workflow falla si una fuente no responde o su formato cambia inesperadamente, en vez de reportar un falso “sin cambios”.

El portal de VUCEM todavía negocia una clave Diffie-Hellman de 1024 bits, que OpenSSL 3 rechaza con su nivel de seguridad por defecto (`DH_KEY_TOO_SMALL`). Solo esa fuente (`legacy_tls=True`) usa el nivel de seguridad 1; conserva la verificación del certificado y del nombre del servidor, y las demás fuentes siguen con la configuración estricta.

```bash
python3 -m dof_diff_lab.web_watch --root .
```

Los primeros resultados solo crean una línea base. Los cambios posteriores generan evidencia determinista y enlazan la fuente oficial. El feed ANAM estaba vacío al verificarlo; no se encontró un catálogo público estable de Anexo 22 en VUCEM ni una sección SAT independiente y verificable de criterios de clasificación arancelaria. Por eso se monitorean los documentos RGCE/Anexo 22 del SAT y la portada VUCEM, mientras que las publicaciones legales y criterios formalizados siguen cubiertos por el monitor primario del DOF. Ninguno de estos límites se presenta como cobertura completa.

## Límites de confianza

- La publicación oficial en `dof.gob.mx` / `sidof.segob.gob.mx` es la única fuente de verdad.
- Tavily queda fuera de la ruta de ingesta: solo localiza URL candidatas y se restringe a hosts oficiales.
- Las etiquetas son coincidencias deterministas de reglas, no probabilidades ni conclusiones jurídicas.
- No se conserva el HTML crudo (`raw_retained: false`); solo su hash.
- El monitor complementario conserva metadatos, enlaces y hashes de fuentes oficiales, separados del catálogo DOF; no persiste HTML ni PDF de terceros.
- Un día sin notas confirmado es `no_edition`; respuestas HTTP/MIME inesperadas son errores, para no confundir una falla de fuente con ausencia de publicación.

## Verificaciones

```bash
for t in entrypoint monitor monitor_workflow public_readiness sources corpus discovery intelligence trade_watch web_watch web_watch_workflow repository_integrity site fulltext backfill topics; do
  python3 tests/check_$t.py
done
```

No requieren red ni secretos. Consulte [`docs/monitor-architecture.md`](docs/monitor-architecture.md) para el diseño y [`SECURITY.md`](SECURITY.md) para reportes responsables.

## Límites de diseño

El sistema se mantiene deliberadamente determinista. SQLite FTS5 basta para el corpus actual y la terminología jurídica exacta; una capa vectorial o LLM solo se justificaría con evaluación que demuestre valor de recuperación. Las conclusiones jurídicas generadas por IA quedan fuera del límite de confianza de este repositorio.

## Licencia

El código es Apache-2.0. El contenido del DOF sigue sujeto a sus términos oficiales; este repositorio no pretende relicenciar publicaciones oficiales ni sustituir el diario.
