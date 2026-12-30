# Dataset: texto completo del DOF

Texto del cuerpo de cada nota del Diario Oficial de la Federación, con sus metadatos y etiquetas, pensado para búsqueda, análisis y entrenamiento de modelos.

## Dónde está

- Un archivo por día: `AAAA-MM-DD.jsonl.gz`, en el release mensual `texto-AAAA-MM` de este repositorio.
- El monitor diario sube el día en curso y repone los 6 días anteriores que falten.
- El workflow `historial.yml` completa hacia atrás hasta 60 fechas por día, desde el 1 de enero de 2020 (cuando entraron la LIGIE y los NICO vigentes y el T-MEC) salvo que se indique otra fecha. De 2025 en adelante guarda también los metadatos en git; antes de 2025 solo sube el texto al release, para no inflar el repositorio (un día con SIDOF pesa unos 400 KB de metadatos). Además: recupera las que no tienen manifiesto y sube el texto de las que ya lo tienen pero no tienen archivo (incluidos los días capturados antes de que existiera el texto). Para una fecha que hace falta ya (por ejemplo, un decreto de 2020), se corre el workflow a mano con `dates: AAAA-MM-DD` y recupera solo esa fecha.
- Solo se sube un día completo: si una nota falla, el día se reintenta en la siguiente corrida. Un día cuyas notas son todas imagen queda como archivo vacío. Si 3 o más notas de un día llegan sin cuerpo, se toma como posible cambio de página del DOF y el día queda pendiente.

## Qué cubre

Todas las notas que publica SIDOF para cada día y edición (matutina, vespertina, extraordinaria), incluidos los avisos judiciales y generales. Hasta el 21-12-2026 el monitor caía siempre al índice HTML del DOF porque SIDOF le respondía 406; ese índice solo trae las notas principales (por ejemplo, 17 de 175 el 13-10-2026). El historial vuelve a capturar con SIDOF esos días.

## Campos (una nota por línea)

Esquema JSON (draft 2020-12): [`dataset.schema.json`](dataset.schema.json). Las pruebas fallan si un registro deja de coincidir con él.

| Campo | Contenido |
|---|---|
| `code` | Código de la nota en el DOF. |
| `publication_date` | Fecha de publicación (AAAA-MM-DD). |
| `edition` | `matutina`, `vespertina` o `extraordinaria`. |
| `title` | Título oficial, o `null` si SIDOF no lo trae (antes del 27-12-2026 esas notas decían «Nota DOF N»). |
| `issuer_primary`, `issuer_secondary` | Poder u organismo y dependencia emisora. |
| `tags` | Etiquetas por reglas sobre el título (tipo de documento, señales, tema), con la versión de reglas. Un tema que sale del emisor y no del título lleva `confidence: low` y `rule_id` `topic.issuer.*`. |
| `url` | Página oficial de la nota en `dof.gob.mx`. |
| `text` | Texto del cuerpo, un párrafo por línea, sin el aviso legal del pie. |
| `text_sha256` | SHA-256 del texto, para verificar integridad. |
| `tables` | Solo en notas con tablas: cada tabla como lista de filas y cada fila como lista de celdas, con los párrafos de una celda unidos por un espacio. Sirve para leer listas de fracciones sin confundir una observación con una descripción partida en dos renglones. No cambia `text` ni `text_sha256`. Los días capturados antes del 26-12-2026 no lo traen hasta que se vuelvan a procesar. |
| `tariff_items` | Fracciones arancelarias de la TIGIE citadas en el texto (8 dígitos, p. ej. `8471.30.01`). |
| `noms` | Claves de Normas Oficiales Mexicanas citadas en el texto (p. ej. `NOM-051-SCFI/SSA1-2010`). |
| `cited_dof_dates` | Fechas (AAAA-MM-DD) de publicaciones anteriores del DOF que el texto cita, para enlazar una nota con lo que modifica. |

## Índice mensual

Desde el 27-12-2026 cada release `texto-AAAA-MM` trae también `AAAA-MM.indice.jsonl.gz`: todas las notas del mes con los mismos campos del archivo del día, menos `text` y `tables`. Sirve para buscar por fecha, tema, emisor, fracción o título en un rango largo sin bajar el texto de cada día; para leer una nota, baja el archivo de su día y compara `text_sha256`. Se rehace cada vez que se sube un día: las notas de esa fecha se reemplazan, no se duplican. Los meses anteriores solo traen los días subidos desde esa fecha.

## Segunda lectura con IA (opcional)

Si el repositorio tiene el secreto `GEMINI_API_KEY`, el monitor diario sube también `AAAA-MM-DD.revision-ia.json`: hasta 60 notas del día revisadas con Gemini (plan gratis), primero las que citan fracciones y luego las de tema `other` y las que solo tienen texto en Word (`AAAA-MM-DD.word.jsonl.gz`; esas llevan `"source": "word"`). No se revisan los Word de sección (ver abajo), porque repiten notas que ya tienen texto. Por nota trae `suggested_topic` (tema sugerido cuando las reglas dijeron `other` o la nota no tiene tema) y, si difieren, `tariff_items_only_in_capture` y `tariff_items_only_in_ai` (solo fracciones que aparecen literalmente en el texto), `ai_summary` (qué hace la nota, en una o dos oraciones) y `ai_changes` (cambios de arancel con `tariff_item`, `before`, `after` y, si la hay, `effective`; solo se guardan si la fracción y las tasas aparecen tal cual en el texto). Son sugerencias para revisión humana: no cambian `text`, `tags` ni `tariff_items` del archivo del día, y no deben usarse como dato oficial.

## Notas sin texto completo

Algunas notas no traen el cuerpo en la página HTML: las publicadas solo como imagen, las de más de 20 MB y las que solo muestran el título (por ejemplo, la LIGIE de 2022, cuyo texto va en un anexo). Desde el 26-12-2026, junto al archivo del día se sube `AAAA-MM-DD.sin-texto.json` con una entrada por nota: `code`, `edition`, `title`, `reason` (`sin_html`, `mas_de_20_mb` o `solo_titulo`), `url` y `document_url` (la versión en Word que ofrece dof.gob.mx). Las notas `solo_titulo` siguen en el JSONL; las otras dos no. El índice se sube siempre junto al archivo del día, aunque esté vacío (`[]`). Los días capturados antes no lo tienen: el historial los vuelve a procesar, unos 60 por corrida diaria, cuando ya no quedan fechas sin texto.

Desde el mismo cambio, la versión en Word (`.doc`) de esas notas se baja de `document_url` y se sube como `AAAA-MM-DD.word.zip`, con un archivo `<code>.doc` por nota. Cada entrada del índice trae `word_file`: el nombre dentro del zip, o `null` si dof.gob.mx no entregó un `.doc` (por ejemplo, si pasa de 100 MB). El zip no se sube si no hay ningún `.doc`. Es el documento tal como lo publica el DOF.

Desde el 26-12-2026 también se sube `AAAA-MM-DD.word.jsonl.gz`: el texto de cada `.doc` del zip, sacado con LibreOffice, una nota por línea con `code`, `publication_date`, `edition`, `title`, `url`, `document_url`, `text`, `text_sha256`, `tariff_items`, `noms` y `cited_dof_dates`. Va aparte del archivo del día porque viene de otra fuente (el Word, no la página). Por ejemplo, el Word de la LIGIE de 2022 (nota 5654292) trae 8,182 fracciones. Si LibreOffice falla, el Word queda guardado y el día se sube igual.

Desde el 30-12-2026 puede haber `AAAA-MM-DD.ocr.jsonl.gz` para notas que dof.gob.mx solo muestra como imagen (sin HTML ni Word). Lo genera a mano el workflow «OCR en sombra» con Tesseract a partir del visor oficial de imágenes, y solo se sube después de revisar una corrida. Cada línea trae `code`, `publication_date`, `url`, `pages`, `method` (`ocr_tesseract_spa`), `reviewed: false`, `note` y `text`. El texto puede tener errores de lectura y parte de la nota siguiente: no lo uses como dato oficial sin cotejarlo con la imagen.

Ojo: SIDOF lista, por cada sección del índice del DOF (por ejemplo, «SECRETARIA DE ECONOMIA»), una entrada sin título y sin HTML. Su `document_url` es el Word de toda la sección, con el texto de todas sus notas, que casi siempre ya están en el archivo del día. Desde el 28-12-2026 esas entradas llevan `"kind": "seccion"` y `issuer_secondary` en `sin-texto.json` y en `word.jsonl.gz`; en los días anteriores se reconocen porque `title` es `null`. No son notas: el 28-12-2026, 19 de las 84 entradas de SIDOF eran secciones.

## Cargarlo

```python
import gzip, json
with gzip.open("2026-12-21.jsonl.gz", "rt", encoding="utf-8") as f:
    notas = [json.loads(linea) for linea in f]
```

## Límites

- Las notas publicadas solo como imagen no tienen texto HTML y no aparecen; antes de 2025 tampoco quedan en git, así que de esos años solo existen las notas con texto. Un día de esos años sin notas queda como archivo vacío.
- El texto viene de la conversión a HTML del DOF; el propio DOF advierte que puede haber caracteres u objetos mal convertidos y que la referencia es la imagen o el PDF de la edición.
- Las etiquetas son coincidencias de reglas sobre el título, no una clasificación jurídica. Las fracciones, NOM y fechas citadas son coincidencias de patrón sobre el texto: una cita no implica que la nota las modifique.
- Es un derivado técnico sin afiliación con el DOF. Antes de redistribuir el dataset conviene confirmar los términos de reutilización de las publicaciones oficiales.

## Cómo citarlo

GitHub muestra "Cite this repository" con los datos de [`CITATION.cff`](../CITATION.cff). Para un archivo concreto, cita el release y el día, por ejemplo `texto-2026-12/2026-12-21.jsonl.gz`, y usa `text_sha256` para comprobar que el texto es el mismo.
