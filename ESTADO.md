# WaveLoad — Estado

> Documento vivo. Se actualiza en cada sesión de trabajo. Las decisiones estables viven en
> `ARQUITECTURA.md` y no se repiten acá.
>
> Convención: `[PENDIENTE: x]` marca algo que todavía no está decidido.

---

## 1. Snapshot

**Fecha:** 2026-09-09

**Dónde está el proyecto:** la infraestructura core está congelada y funcionando
(sprints 1 a 4.4.1 cerrados). El pipeline completo de descarga → conversión →
etiquetado → librería → análisis → grafo → set → export está construido y probado:
559 tests pasan, la librería real tiene 784 tracks con 781 analizados y **3127 tags
automáticos ya asignados**.

**En qué estoy trabajando ahora:** en el arranque del motor de Collections. El modelo
quedó elegido (tags/queries por capas) después de descartar grafos, smart albums, canvas
espacial y línea de tiempo. El proyecto ya está bajo git (primer commit `62ff75a`). El
botón "Colecciones" sigue deliberadamente oculto en `ui/shell/sidebar.py` para no dejar un
callejón sin salida en la navegación.

---

## 2. Definición de "v1 terminado" — PROPUESTA

> Esta checklist **es una propuesta**, no algo que haya sido decidido antes. Revisala y
> cerrala; hasta entonces, v1 no tiene un límite acordado.

v1 es distribuible a otros DJs, no solo de uso personal. Eso agrega requisitos de
empaquetado y de primer arranque que no existirían en una herramienta privada.

**Motor de Collections**
- [x] Esquema de tags migrado sobre la DB real sin pérdida de datos (2026-09-09)
- [ ] Tagging manual: asignar y quitar tags a un track y a una selección múltiple
- [x] Tags derivados: los 781 tracks analizados tienen sus tags (2343 asignaciones) y
      cada track nuevo los recibe al analizarse, vía `TrackAnalyzedEvent`
- [x] Tags heredados: los 784 tracks tienen su tag de plataforma (784 asignaciones) y
      cada track nuevo lo recibe al crearse, vía `TrackCreatedEvent` (que emiten tanto la
      descarga como el import). Ningún track tiene `source_playlist_name` poblado todavía,
      así que el namespace `playlist` sigue sin valores — es el pipeline de descarga el que
      no llena esa columna, no el tagging
- [ ] Tags por IA: clasificación de género/mood funcionando end-to-end
- [~] Builder de capas: la lógica está entera y probada (crear, reordenar,
      activar/desactivar, borrar, y el conteo por capa en una sola consulta); falta la UI
- [x] Evaluación compilada a SQL, con AST persistido y versionado
- [~] Crates manuales: crear, agregar, reordenar y borrar funciona y persiste; falta la UI
- [ ] Escritura de tags al ID3

**Integración**
- [ ] El workspace "Colecciones" es visible en el sidebar y funciona
- [ ] Desde una collection se puede generar el grafo
- [ ] Desde una collection se puede generar un set
- [ ] Desde una collection se puede exportar a M3U8 y XML de Rekordbox

**Calidad y distribución**
- [x] Repositorio bajo control de versiones
- [~] `requirements.txt` completo; falta verificarlo en un venv limpio de verdad
- [~] Suite de tests en verde (329), con cobertura del AST y del compilador; falta la
      del evaluador de capas y la de la UI
- [ ] Primer arranque limpio: librería vacía, sin errores, con un camino obvio a la
      primera descarga o import
- [ ] Los errores se muestran como mensajes entendibles, no como trazas
- [ ] Instalador `.exe` que corre en una máquina sin Python ni FFmpeg preinstalados
- [x] Criterio de rendimiento definido y medido: 100 ms la primera página de resultados
      y 1 s el conteo exacto por capa, sobre una librería de 50.000 tracks. Los dos se
      cumplen hoy con margen (ver la sección 4.5 de `ARQUITECTURA.md`)

**No entra en v1:** ver la sección 7 de `ARQUITECTURA.md`.

---

## 3. Hecho / En curso / Pendiente

### Hecho

**Core y descarga**
- Pipeline asíncrono de descarga con `yt-dlp`, máquina de estados con transiciones
  validadas (`core/state_machine.py`), reintentos y recuperación ante fallos
- `SettingsService` centralizado como única fuente de verdad de configuración
- Event bus con `TrackDownloadedEvent` / `TrackCreatedEvent`
- Sanitización única de rutas (`build_final_mp3_path`) y prevención de duplicados
- Resolución de streams, cookies de navegador, resolver de Spotify para metadata

**Librería y datos**
- Esquema SQLite con migraciones idempotentes y transaccionales que corren en cada
  arranque; deduplicación de assets e índice UNIQUE sobre `track_assets.file_path`
- Columnas `source_*` ya presentes y pobladas
- Repositorio con inyección de dependencias (`SqliteTrackRepository`)
- Pipeline de importación de archivos locales con diálogos de selección y progreso
- Metadata + ID3 + carátulas embebidas; limpieza de nombres de archivo
- **784 tracks reales en la librería**

**Análisis y musicología**
- BPM, clave en notación Camelot (perfiles Shaath) y energía 1–10, con librosa
- **781 de 784 tracks analizados**
- Motor de compatibilidad armónica completo (rueda Camelot, ventana ±12% de BPM)
- `SimilarityEngine` con pesos configurables y renormalización
- Grafo de conocimiento con NetworkX: k-NN top-6, umbral 70, layout estable entre builds,
  comunidades, path finder
- `SetBuilderService`: greedy + 2-opt sobre curvas de energía por tipo de evento
- Export a M3U8 extendido y a XML de Rekordbox

**UI**
- Shell de 5 zonas (`AppShell`: toolbar, sidebar, workspace, context panel, bottom
  workspace) con splitters
- Design system modular en `ui/theme/` (colores, spacing, tipografía, iconos)
- Workspaces: Descargas, Librería, Grafo, Ajustes
- `LibraryWorkspace` desacoplado vía `LibraryService`

**Motor de Collections**
- **Vocabulario de tags** en `domain/tags.py`: 9 namespaces cerrados, `TagSource`,
  normalización de valores a slug, `Tag` y `TagAssignment`. Módulo puro, 23 tests
- **Esquema migrado sobre la librería real** (2026-09-09): `tags`, `track_tags`,
  `collections`, `collection_layers`, `crates`, `crate_entries` + 8 índices, vía
  `DatabaseManager._migrate_collections_schema`. Aditiva, idempotente, corrida primero
  contra un backup: 784 tracks / 784 assets / 781 análisis intactos, `integrity_check` ok,
  `foreign_key_check` vacío. 21 tests sobre DB temporal
- **`TaggingService`** (`services/tagging_service.py`, puro, sin Qt): funciones
  `bpm_bucket` / `key_value` / `energy_band` / `derived_tags` / `inherited_tags`, y el
  servicio con `sync_derived`, `sync_inherited`, `backfill_derived` y `backfill_inherited`
  (transacción única, reporte con contadores, callback de progreso)
- **AST de predicados** en `domain/query_ast.py`: los 9 operadores cerrados de la
  sección 4.4 de `ARQUITECTURA.md`, con validación estricta (operador, campo, forma y
  llaves inesperadas), `to_dict`/`parse` round-trip, `walk()` y `describe()` legible.
  `AST_VERSION = 1`. 61 tests
- **Compilador de AST a SQL** en `services/query_compiler.py`: cada nodo a un fragmento
  parametrizado (ningún valor del usuario llega a ser parte de la sentencia; hay un test
  que lo verifica con un `DROP TABLE` de prueba), `build_track_ids_query` y
  `build_count_query`. 45 tests, la mayoría ejecutando SQL de verdad contra una librería
  de prueba con casos borde (track sin analizar, `%` tipeado por el usuario, etc.)
- **Modelo de Collections** en `domain/collections.py`: `SmartCollection` (pila
  ordenada, inmutable, con `with_layer` / `without_layer` / `with_layer_toggled` /
  `with_layer_moved`), `QueryLayer`, `LayerMode`, `SortSpec` y `Crate`
- **Evaluador de la pila** en `services/collection_evaluator.py`: el fold
  `filter` / `exclude` / `union` compilado como cadena de CTEs, `sort` y `limit` una sola
  vez al final, paginado con `offset`, conteo por capa en una sola consulta y `explain()`
  para diagnosticar. 69 tests
- **Persistencia de collections y crates** en `storage/collection_repository.py`:
  guardar reemplaza la pila entera en una transacción, el AST viaja como JSON, y una
  `ast_version` futura se rechaza con un error claro en vez de leerse con reglas viejas.
  42 tests
- **`LayerForm`** (`services/layer_form.py`): la traducción entre el formulario plano
  que edita el builder —condiciones unidas por AND u OR, cada una negable— y el AST, en
  las dos direcciones. Un AST que no entra en el formulario devuelve `None` en vez de
  recortarse: esa capa se muestra de sólo lectura. 40 tests
- `SqliteTagRepository.values_in_namespace()` y `usage_by_namespace()`, que son lo que
  llena los desplegables del builder con los valores que la librería tiene de verdad,
  ordenados por uso
- **`CollectionService`** (`services/collection_service.py`): la fachada que va a
  consumir el workspace. Ciclo de vida (crear con nombre libre, renombrar, duplicar,
  borrar), edición de la pila (agregar / sacar / prender / mover capas, sort y límite),
  paginado con tracks resueltos, conteo por capa, avisos sobre la pila y **congelar a
  crate**. 46 tests
- `SqliteTrackRepository.get_by_ids()`, que resuelve una página de resultados conservando
  el orden que dio la query (agregado también al contrato `TrackRepository`)
- **Etiquetado automático enganchado al pipeline** (`services/auto_tagging_service.py`):
  `TrackCreatedEvent` → tags `inherited`, `TrackAnalyzedEvent` → tags `derived`. Un track
  nuevo nace etiquetado sin depender del backfill. Se agregó `TrackAnalyzedEvent` al event
  bus y `AnalysisCoordinator` lo emite **sólo si el análisis se persistió**. Cableado en
  `application/bootstrap.py`; verificado levantando el contenedor real con Qt. 18 tests
- **Verificado de punta a punta contra una copia de la librería real:** crear una
  collection de 3 capas, guardarla, releerla por nombre y evaluarla da
  784 → 207 → 89 → 85 tracks en 3,8 ms, y el crate de 8 tracks sobrevive el round-trip
- **Medición de rendimiento real** con `tools/bench_queries.py` y
  `tools/make_synthetic_library.py` (librería sintética de 50.000 tracks / 307.744 tags,
  con la distribución de BPM de la real). Ver la tabla de la sección 4.5 de
  `ARQUITECTURA.md`
- **`SqliteTagRepository`** (`storage/tag_repository.py`): vocabulario, asignaciones y
  `set_tags_for_source`, que es la operación que hace idempotente el recálculo — borra
  sólo filas de su propia fuente, así que lo manual nunca se toca
- **Backfill corrido sobre la librería real** (2026-09-09) con
  `tools/backfill_tags.py`: 2343 tags `derived` sobre los 781 analizados + 784 `inherited`
  = **3127 asignaciones, 0 errores, 0 tracks sin tag**. Segunda corrida: 0 cambios
  (idempotencia verificada sobre datos reales). Vocabulario resultante: 9 buckets de bpm,
  24 claves Camelot, 4 bandas de energía, 2 plataformas
- `db_manager` pasó a ser **perezoso** (`get_db_manager()` + PEP 562) y
  `SqliteTrackRepository` acepta un `DatabaseManager` inyectado: importar
  `infrastructure.database` ya no corre migraciones contra la base real del usuario

**Calidad y repositorio**
- **Repositorio git inicializado** (2026-09-09). Primer commit `62ff75a` con los 118
  archivos de código; `.gitignore` excluye `*.db`, `*.log`, `mp3_downloads/`,
  `waveload_cache.json`, `build/`, `dist/` y `.claude/settings.local.json`. Sin remoto.
- **`requirements.txt` completo**: se agregaron `networkx` (lo importa
  `services/graph_service.py`; estaba solo en `WaveLoad.spec`) y `numpy` (uso directo).
  Verificado que los 9 imports de terceros del árbol tienen su paquete declarado.
- **559 tests pasan** (`pytest`, ~89 s), todos headless sobre servicios sin Qt
  (baseline de la sesión: 104)
- QA E2E en `qa_e2e.py`
- `WaveLoad.spec` de PyInstaller existente, `console=False`, con manejo de logging para
  builds sin consola

### En curso

- Paquete de contexto del proyecto (`ARQUITECTURA.md` + `ESTADO.md`) — esta sesión

### Pendiente

**Motor de Collections**
- **Optimización identificada y medida, no implementada:** una capa cuyo predicado mira
  sólo columnas de análisis podría leer directo de `track_analysis` (322 ms → 156 ms en
  una pila de 3 capas sobre 50.000 tracks). No es correcta en general —un track sin fila
  de análisis desaparecería, y `bpm is_null` o un `range` bajo un `NOT` tienen que
  devolverlo— así que exige detectar antes que el predicado sea "positivo". Ver 4.5 de
  `ARQUITECTURA.md`
- Servicio de tagging **manual** (asignar/quitar desde la UI, individual y en lote)
- Tagging por IA — no existe nada: `track_embeddings` tiene 0 filas y no hay modelo
  integrado
- Escritura de tags al ID3
- `CollectionsWorkspace` completo y su entrada en el sidebar
- Conexión Collections → grafo / set builder / export

**Deuda técnica identificada**
- `pillow` está declarado en `requirements.txt` y como hidden import en `WaveLoad.spec`,
  pero ningún módulo importa `PIL`. Verificar si el build lo necesita de verdad o si es
  peso muerto en el `.exe`
- Falta verificar `requirements.txt` en un venv limpio de verdad (hoy solo se verificó que
  todo import de terceros tiene paquete declarado, contra el entorno ya instalado)
- `LibraryService.scan_library()` y `check_missing_files()` son stubs que solo loguean
- La barra de búsqueda del toolbar está marcada como stub en el código
- `Track.energy` es `int` (1–10) pero `track_analysis.energy_level` es `REAL`: la
  conversión está implícita y sin verificar
- Hay tres archivos `.db` sueltos en la raíz (`waveload_library.db`, su backup y
  `waveload_library.orphan-backup.db`) sin política de retención
- `waveload_error.log` pesa 4,3 MB sin rotación
- `application/bootstrap.py` construye el `ApplicationContainer` entero **al importarse**:
  importar el módulo levanta Qt y corre migraciones contra la librería real. Es el mismo
  patrón que ya se corrigió en `infrastructure/database.py`. Por eso el test que verifica
  el cableado lee el archivo en vez de importarlo
- Las conexiones SQLite se abren con `with db.get_connection() as conn`, que en sqlite3
  hace commit pero **no cierra**: las conexiones quedan vivas hasta que las recolecta el
  GC. En Windows eso impide borrar o mover el archivo de la base mientras el proceso
  vive. Patrón heredado de `SqliteTrackRepository`; `tools/backfill_tags.py` lo saltea con
  un `gc.collect()` explícito

---

## 4. Decisiones abiertas

Ordenadas por cuánto bloquean.

**1. IA como fuente de tags en v1 — el mayor riesgo del alcance**
Está dentro de v1 por decisión explícita, pero no hay nada: `track_embeddings` está en 0
y ningún modelo está integrado. Es el único ítem de v1 sin ninguna base construida, y
además es el que empuja el tamaño del `.exe` y el tiempo de primer arranque.
Opciones: (a) integrar un modelo local de clasificación por audio; (b) derivar género de
metadata externa en lugar de audio; (c) sacar la IA de v1 y dejar las otras tres fuentes
de tags, que sí se apoyan en lo ya construido.

**2. Distribución: alcance de plataformas y condiciones legales**
v1 es distribuible a otros DJs. Eso abre dos cosas nunca discutidas: si macOS entra o no,
y bajo qué términos se distribuye una aplicación que incorpora `yt-dlp` (licencias de las
dependencias, y las condiciones de uso de las plataformas de origen).

### Decididas provisionalmente esta sesión (2026-09-09)

Las cinco están anotadas con su fila en la tabla de la sección 5 de `ARQUITECTURA.md`,
incluida la columna "qué la revertiría". Se tomaron sin consulta, eligiendo la opción más
defendible, y están para revertirse si el uso real las contradice.

| Ex-decisión | Qué se eligió | Por qué en una línea |
|---|---|---|
| 2. Frame ID3 | `TXXX:WAVELOAD_TAGS` | Único destino aditivo: no pisa `GRP1`/`COMM`, que pueden tener contenido del usuario |
| 3. Namespaces | 9 cerrados; el usuario crea valores, no namespaces | Abrirlos después es un botón; cerrarlos después es migrar datos |
| 4. Operadores | 9 ops, 10 campos, sin `in_collection`, temporales sólo sobre columnas que existen | Nada del compilador depende de datos que hoy no están |
| 5. Conflicto manual/automático | Coexisten; el recálculo borra sólo su propia `source` | La PK `(track_id, tag_id, source)` ya lo permite sin costo |
| — | Valores normalizados a slug | Sin eso `Techno`/`techno`/`TECHNO` son tres tags |
| 6. Criterio de rendimiento | 100 ms la primera página, 1 s el conteo por capa, medido sobre 50.000 tracks | Paginar puede cortar temprano y contar no: son dos operaciones con perfiles distintos |
| ¿Congelar a crate? | Sí, y el crate queda independiente de su origen | Guardar la referencia reintroduce la ambigüedad que separar las dos entidades vino a sacar |

---

## 5. Próximos 3 pasos

**Toda la lógica del motor de Collections está construida y probada** (559 tests
headless): esquema, tags, AST, compilador, evaluador de capas, persistencia, fachada para
la UI, traducción formulario↔AST y enganche al pipeline. **Lo único que falta para que se
use es la interfaz.**

**1. `CollectionsWorkspace`.**
Todo lo que necesita está listo y probado: `list_names()` para la lista de collections,
`layer_counts()` para el conteo al costado de cada capa, `page(offset, page_size)` para la
grilla, `warnings()` para los avisos, `namespace_values()` para los desplegables,
`LayerForm` para el diálogo de editar una capa y `freeze_to_crate()` para el botón de
congelar. Tres cosas a tener en cuenta desde el diseño:
- **`layer_counts()` es la operación más cara del motor** (décimas de segundo sobre 50.000
  tracks) y tiene que pedirse fuera del hilo de dibujo.
- Una capa cuyo AST no entra en el formulario plano (`LayerForm.is_editable()` da falso)
  se muestra de sólo lectura con su `describe()`, no se recorta.
- **"Colecciones" no se agrega al sidebar hasta que esto funcione de punta a punta.**

**2. Tagging manual desde la librería.**
Asignar y quitar tags a un track y a una selección múltiple, sobre `MANUAL_NAMESPACES`
(`genre`, `mood`, `context`, `status`). `SqliteTagRepository` ya tiene `assign` /
`unassign` / `tags_for_track`; falta el diálogo y la acción en lote.

**3. Escritura de tags al ID3.**
`TXXX:WAVELOAD_TAGS` con la lista `namespace:value` separada por `;`, con Mutagen, como
efecto secundario asíncrono de la asignación. Es lo que hace que la curaduría sobreviva a
WaveLoad, y es el último ítem de v1 que no depende de ninguna decisión abierta.

Después: conectar Collections al grafo / set builder / export, y la decisión abierta 1 (la
IA como fuente de tags), que sigue siendo el único ítem de v1 sin ninguna base construida.

## 6. Log de handoffs

<!-- Formato sugerido por entrada:
### AAAA-MM-DD
**Hecho:** …
**Decidido:** …
**Bloqueado en:** …
**Siguiente:** …
-->

### 2026-09-09 — unidad 1: git + entorno reproducible
**Hecho:** `git init` en la raíz (sin remoto, no se pushea a ningún lado). `.gitignore`
ampliado para excluir datos del usuario (`*.db`, `mp3_downloads/`, `waveload_cache.json`),
logs y artefactos de build. Primer commit `62ff75a` con 118 archivos. `requirements.txt`
completado con `networkx` y `numpy`. Smoke test de import de los 12 módulos principales +
suite completa: 104/104 en verde.
**Decidido:** no se versionan las `.db` — la librería es dato del usuario, no del
repositorio. Los backups siguen viviendo sueltos en la raíz hasta que haya política de
retención.
**Bloqueado en:** nada.
**Siguiente:** cerrar decisiones 2, 3 y 4 y escribir la migración de tags.

### 2026-09-09 — unidad 2: decisiones 2/3/4/5 + esquema de Collections migrado
**Hecho:** `domain/tags.py` (vocabulario cerrado de 9 namespaces, `TagSource`,
normalización a slug, `Tag`, `TagAssignment`) y
`DatabaseManager._migrate_collections_schema`, que crea las seis tablas del motor con sus
ocho índices. La migración se corrió **primero contra una copia**
(`waveload_library.premigration-20260909-132020.db`) y se verificó que los conteos de
`tracks` / `track_assets` / `track_analysis` no cambian, que `integrity_check` da ok y que
`foreign_key_check` vuelve vacío, antes de dejarla correr sobre la base real. 44 tests
nuevos; suite total 148/148 en verde.
**Decidido:** las decisiones 2, 3, 4 y 5 de la lista de abiertas, más la normalización a
slug (ver la tabla de la sección 4 y las filas nuevas en la sección 5 de
`ARQUITECTURA.md`). Todas provisionales.
**Efecto colateral resuelto:** `infrastructure.database` construía el `DatabaseManager`
global al importarse, así que cualquier import corría migraciones contra la librería real
del usuario. Ahora es perezoso (`get_db_manager()`) y `SqliteTrackRepository` acepta uno
inyectado, que es lo que permite testear el esquema sobre una DB temporal.
**Bloqueado en:** nada.
**Siguiente:** `TagService` y los tags derivados de los 781 tracks analizados.

**Secciones de `ARQUITECTURA.md` que cambiaron en esta unidad:** 4.1 (namespaces), 4.2
(política de conflicto), 4.4 (lista cerrada de operadores y campos), 4.6 (nombres de tabla
congelados), 4.7 (frame ID3 y lectura), y 5 (siete filas nuevas en la tabla de
decisiones).

### 2026-09-09 — unidad 3: TagService y backfill de tags automáticos
**Hecho:** `services/tagging_service.py` (lógica pura), `storage/tag_repository.py`
(persistencia) y `tools/backfill_tags.py` (script de corrida masiva, con `--dry-run` y
backup automático). 75 tests nuevos; suite total 223/223 en verde.

Corrida real sobre `waveload_library.db`, con backup previo
(`waveload_library.pre-backfill-20260909-133153.db`) y un dry-run sobre copia descartable
antes: **2343 tags `derived`** sobre los 781 tracks analizados (3 por track: bpm, clave,
energía) y **784 `inherited`** (plataforma de origen), total 3127 asignaciones, 0 errores,
ningún track sin tag. La segunda corrida reportó 0 cambios: la idempotencia está
verificada sobre datos reales, no sólo en tests.

**Decidido (provisional):**
- Buckets de BPM por década, con `under-100` y `170-plus` como extremos abiertos. El tag
  es para navegar y facetar; la precisión la da el nodo `range` sobre la columna.
- Bandas de energía `low` 1-3 / `mid` 4-6 / `high` 7-8 / `peak` 9-10. Sobre la librería
  real reparte 37 / 191 / 303 / 250, que es un reparto usable y no un histograma con un
  solo pico.
- Una clave que no matchea el patrón Camelot (`1..12` + `A`/`B`) no genera tag en vez de
  generar uno basura. Lo mismo un BPM fuera de 20–300.
- `source` y `playlist` son dos namespaces separados, no uno: son dos ejes distintos y
  filtrar por plataforma no es lo mismo que filtrar por playlist.

**Ojo para quien siga:** `source_playlist_name` está en NULL en los 784 tracks, así que el
namespace `playlist` existe en el código pero todavía no tiene un solo valor en la
librería. No es un bug del tagging: es que el pipeline de descarga nunca llenó esa
columna. Verificarlo antes de dar por rota la herencia de playlist.

**Bloqueado en:** nada.
**Siguiente:** el AST del motor de queries.

**`ARQUITECTURA.md` no cambió en esta unidad** (las decisiones de buckets y bandas son
parámetros de implementación, no arquitectura; quedan registradas acá).

### 2026-09-09 — unidad 4: AST de predicados
**Hecho:** `domain/query_ast.py` con los nueve operadores cerrados (`and`, `or`, `not`,
`tag`, `tag_any`, `range`, `compare`, `text`, `source`), constructores cómodos (`and_`,
`or_`, `tag`, `range_`, …), serialización `to_dict()` / `parse()` con round-trip
verificado para cada tipo de nodo, `walk()` en preorden y `describe()` legible.
61 tests nuevos; suite total 284/284 en verde.

**Decidido (provisional):**
- **El AST vive en `domain/`, no en `services/`.** Es estructura de datos con reglas de
  validación, no lógica de negocio, y `domain` es la capa sin dependencias hacia afuera —
  lo que permite que `services/query_compiler.py` dependa de él y no al revés. El
  compilador sí va en `services/`.
- **El parseo es estricto y falla fuerte.** Una llave inesperada, un operador desconocido o
  un rango invertido levantan `QueryASTError` con mensaje en castellano. Una collection
  guardada que no se puede evaluar tiene que decirlo; devolver resultados incompletos en
  silencio es peor que un error.
- `range` es un intervalo **cerrado** (min y max inclusive) y admite un solo extremo.
- El valor de un nodo `text` **no** se slugifica (a diferencia de un tag): es texto de
  búsqueda, no identidad.
- `in_collection` está fuera de v1 y hay un test que verifica que su AST es rechazado, no
  ignorado.

**Bloqueado en:** nada.
**Siguiente:** el compilador de AST a SQL.

**`ARQUITECTURA.md` no cambió en esta unidad**: el AST implementa exactamente la sección
4.4 tal como quedó escrita en la unidad 2.

### 2026-09-09 — unidad 5: compilador de AST a SQL, y la primera medición honesta
**Hecho:** `services/query_compiler.py` traduce cada nodo del AST a un fragmento de SQL
parametrizado sobre `tracks LEFT JOIN track_analysis`. El LEFT JOIN es lo que mantiene en
la librería a los tracks sin analizar (3 de los 784 reales); con un JOIN interno
desaparecerían de toda query. 45 tests nuevos, la mayoría ejecutando SQL contra una
librería de prueba. Suite total 329/329 en verde.

**Medición:** se generó una librería sintética de 50.000 tracks y 307.744 asignaciones de
tag (`tools/make_synthetic_library.py`, con la distribución de BPM de la librería real, no
uniforme) y se midió con `tools/bench_queries.py`. La primera versión del compilador daba
**1929 ms** en el peor predicado. Dos cambios lo bajaron a **518 ms**:

1. Sacar el `COALESCE` del predicado de nivel superior. Era redundante —un `WHERE` ya
   descarta las filas que dan NULL— y le impedía a SQLite usar el índice.
2. Compilar los nodos `tag` a `id IN (subconsulta)` en lugar de `EXISTS` correlacionado.
   El `EXISTS` se re-evalúa una vez por track; la subconsulta se materializa una sola vez.

Los dos están documentados con sus números en el código y en la sección 4.5 de
`ARQUITECTURA.md`.

**El hallazgo que importa:** el costo no está en materializar filas sino en recorrer.
`COUNT(*)` y traer todos los ids cuestan casi lo mismo (250 vs 275 ms), pero la primera
página (`LIMIT 200`) del mismo predicado cuesta **0,6 ms**, y la del predicado hostil
**22 ms**. O sea: una UI que pagina no tiene problema de latencia ni a 50.000 tracks. El
que sí lo tiene es el **conteo exacto por capa** del builder, porque un `COUNT` no puede
cortar temprano. Eso hay que resolverlo en el diseño del builder —conteo asincrónico o
aproximado—, no en el motor.

**Decidido (provisional):** el criterio de rendimiento (decisión abierta 6, ahora cerrada)
son dos presupuestos, no uno: **100 ms para la primera página** y **1 s para el conteo por
capa**, ambos medidos sobre una librería de 50.000 tracks. Los dos se cumplen hoy con
margen. La decisión de no cachear queda confirmada con evidencia, no con un argumento.

**Bloqueado en:** nada.
**Siguiente:** el evaluador de la pila de capas.

**Secciones de `ARQUITECTURA.md` que cambiaron:** 4.5 (dos detalles de compilación con sus
números, y la tabla de latencias medidas) y 5 (la fila de "sin caché" pasa a estar
confirmada con medición, y se agrega la fila del criterio de rendimiento).

### 2026-09-09 — unidad 6: modelo de Collections y evaluador de la pila de capas
**Hecho:** `domain/collections.py` (`SmartCollection`, `QueryLayer`, `LayerMode`,
`SortSpec`, `Crate`) y `services/collection_evaluator.py`, que compila el fold de capas a
una cadena de CTEs y lo ejecuta. Incluye paginado, conteo total, conteo por capa en una
sola consulta y `explain()`. 75 tests nuevos; suite total 404/404 en verde.

**Decidido (provisional):**
- **Las entidades son inmutables.** `with_layer`, `without_layer`, `with_layer_toggled` y
  `with_layer_moved` devuelven copias. Una pila de capas que se edita en el lugar hace
  imposible un "deshacer" y muy fácil que la UI y la DB se desincronicen.
- **Las posiciones se compactan al borrar y al mover.** Siempre son 0..n-1, sin huecos,
  que es lo que el índice UNIQUE `(collection_id, position)` del esquema espera.
- **`NULLS LAST` en el orden.** Un track sin analizar no debería encabezar un orden por
  BPM sólo por no tener BPM.

**Lo que la medición dijo y no era lo esperado:** el hallazgo de la unidad 5 —que paginar
es barato— **no se traslada a una pila de capas**. Sobre 50.000 tracks, la pila de ejemplo
de tres capas tarda 367 ms tanto para el resultado completo como para la primera página:
la cadena de CTEs obliga a materializar cada capa antes de poder cortar, y el `ORDER BY`
necesita el resultado entero. O sea: **el presupuesto de 100 ms para la primera página se
cumple con un predicado suelto y no se cumple con una pila de tres capas.** Queda anotado
como tal, sin mover el presupuesto para que dé.

Dos elisiones ya aplicadas bajaron esa pila de 399 ms a 367 ms: no emitir la CTE de la
base cuando la primera capa es `filter`, y no arrastrar el `LEFT JOIN track_analysis` en
capas que sólo miran tags. La tercera —leer directo de `track_analysis`— vale 2x pero no
es correcta en general y está documentada con su condición de aplicabilidad en 4.5.

**Bloqueado en:** nada.
**Siguiente:** el repositorio de collections y crates.

**Sección de `ARQUITECTURA.md` que cambió:** 4.5, con la tabla de latencias de la pila de
capas, las dos elisiones aplicadas y la optimización pendiente con su caveat.

### 2026-09-09 — unidad 7: persistencia de collections y crates
**Hecho:** `storage/collection_repository.py`, con `save` / `get` / `get_by_name` /
`list_all` / `list_names` / `delete` / `exists` para collections y su equivalente para
crates. 42 tests nuevos; suite total 447/447 en verde.

**Verificación de punta a punta sobre una copia de la librería real** (no sobre la real:
crear una collection de demostración habría dejado datos que el usuario no pidió). Crear
una collection de tres capas, guardarla, releerla por nombre y evaluarla da
**784 → 207 → 89 → 85** tracks en **3,8 ms**, con el conteo por capa correcto y el crate
de 8 tracks sobreviviendo el round-trip.

**Decidido (provisional):**
- **Guardar reemplaza la pila entera**, en una transacción: borra las capas y las reescribe.
  Diferenciar capa por capa es más código para ahorrar un trabajo que no existe — una pila
  tiene unidades de capas, no miles.
- **Una `ast_version` mayor a la que entiende el binario se rechaza** con
  `UnsupportedAstVersion` en vez de leerse igual. Leer con reglas viejas una collection
  guardada por una versión nueva devuelve resultados silenciosamente equivocados, que es
  peor que no abrirla.
- **`list_names()` no carga las capas.** El sidebar tiene que poder listar sin parsear el
  AST de todas las pilas guardadas.
- Un `ast_json` ilegible se reporta **con el id de la capa**, para poder ir a mirarla.

**Detalle chico con historia:** la etiqueta del conteo por capa usaba una flecha `→` y
reventó con `UnicodeEncodeError` en la consola de Windows, que es cp1252. Se cambió por
`->` y hay un test que verifica que la etiqueta se puede codificar en cp1252. El proyecto
ya venía de tener problemas de logging en builds sin consola; no es una casualidad que
haya aparecido.

**Bloqueado en:** nada.
**Siguiente:** enganchar el tagging automático al pipeline, para que un track nuevo nazca
etiquetado sin correr el backfill a mano.

**`ARQUITECTURA.md` no cambió en esta unidad.**

### 2026-09-09 — unidad 8: el tagging automático se engancha al pipeline
**Hecho:** `services/auto_tagging_service.py`, que escucha el event bus y mantiene al día
lo que no pone el usuario: `TrackCreatedEvent` → tags `inherited`, `TrackAnalyzedEvent` →
tags `derived`. Se agregó `TrackAnalyzedEvent` a `core/event_bus.py` y
`AnalysisCoordinator` lo emite después de persistir. Cableado en
`application/bootstrap.py`. 18 tests nuevos; suite total 465/465 en verde.

**Verificado levantando el contenedor real** (con `QApplication` y `QT_QPA_PLATFORM=offscreen`):
los dos handlers quedan suscriptos y el repositorio ve las 3127 asignaciones de la
librería. La librería real quedó intacta: 784 / 784 / 781, `integrity_check` ok.

**Decidido (provisional):**
- **El enganche va por el event bus, no por llamada directa.** `AnalysisCoordinator` vive
  del lado de Qt y no tiene por qué conocer al motor de tags; emite un evento y quien
  quiera reacciona. Es el mismo patrón que ya usaba la descarga.
- **`TrackAnalyzedEvent` se emite sólo si el análisis se persistió.** Emitirlo tras un
  `save` fallido etiquetaría el track con valores que después nadie puede leer.
- **Un fallo del etiquetado nunca rompe el pipeline.** Se loguea y se sigue: que no se haya
  podido escribir un tag no puede impedir que un track entre a la librería. El backfill es
  la red de seguridad, y hay un test que verifica que deja el track exactamente igual que
  el hook — o sea que correrlo repara sin duplicar.

**Ojo para quien siga:** `application/bootstrap.py` construye el contenedor entero al
importarse, así que importar ese módulo levanta Qt y corre migraciones contra la librería
real. Es el mismo patrón que ya se corrigió en `infrastructure/database.py` y quedó
anotado como deuda; por eso el test del cableado lee el archivo en vez de importarlo.

**Bloqueado en:** nada.
**Siguiente:** el `CollectionsWorkspace`. Es lo único que separa al motor de ser usable.

**`ARQUITECTURA.md` no cambió en esta unidad.**

### 2026-09-09 — unidad 9: `CollectionService`, la fachada para la UI
**Hecho:** `services/collection_service.py`, que compone el repositorio de collections, el
evaluador y el repositorio de tracks, y expone lo que un workspace necesita ya resuelto.
Se agregó `get_by_ids()` a `TrackRepository` y a su implementación SQLite, que es lo que
convierte una página de ids en tracks conservando el orden de la query (una consulta para
los tracks y una para sus assets, no una por track). 46 tests nuevos; suite total 511/511
en verde.

**Por qué existe esta capa:** sin ella el `CollectionsWorkspace` terminaría orquestando
tres objetos y traduciendo ids a tracks a mano, que es exactamente la lógica que no puede
vivir en un widget. Con ella el workspace es delgado y todo lo que decide está testeado
headless.

**Decidido (provisional):**
- **"Congelar a crate" existe, y el crate queda independiente de su origen.** Cierra la
  decisión abierta que quedaba en la sección 3 de `ARQUITECTURA.md`. Guardar una
  referencia obligaría a definir qué pasa cuando la collection cambia, y cualquier
  respuesta reintroduce la ambigüedad que separar las dos entidades vino a sacar. El
  rastro queda en el nombre por defecto (`"<collection> (congelada)"`), que es algo que el
  usuario lee.
- **Toda edición de la pila guarda y devuelve la collection releída**, no la que se mandó:
  la UI dibuja lo que quedó en la base.
- **`warnings()` en vez de validaciones.** Una capa `union` primera, todas las capas
  apagadas, o un límite sin orden son cosas válidas que el usuario probablemente no quiso.
  Rechazarlas sería mentir; avisarlas es lo que corresponde.
- **Crear una collection no pide nombre**: `create_unique()` inventa uno libre. No tiene
  sentido hacer elegir un nombre antes de dejar ver qué se está armando.

**Bloqueado en:** nada.
**Siguiente:** el `CollectionsWorkspace`.

**Sección de `ARQUITECTURA.md` que cambió:** 3 (se resuelve el `[PENDIENTE]` de "congelar a
crate") y 5 (una fila nueva en la tabla de decisiones).

### 2026-09-09 — unidad 10: la traducción formulario ↔ AST
**Hecho:** `services/layer_form.py`, más `values_in_namespace()` / `usage_by_namespace()`
en el repositorio de tags y su exposición en `CollectionService`. 48 tests nuevos; suite
total 559/559 en verde.

**Por qué esto es una unidad aparte del workspace:** el AST admite anidamiento arbitrario y
un formulario razonable no. Decidir qué subconjunto edita el builder, y cómo se traduce en
las dos direcciones, es lógica — y como tal se testea headless, en `services/`, antes de
escribir un solo widget. Cuando llegue el workspace, el diálogo de editar una capa va a ser
dibujo y nada más.

**Decidido (provisional):**
- **El formulario es plano: una lista de condiciones unidas por AND o por OR, cada una
  negable.** Cubre las tres capas del ejemplo de `ARQUITECTURA.md` y lo que un DJ arma en
  la práctica, sin meter un editor de árbol en la primera versión.
- **Un AST que no entra en el formulario devuelve `None`, no se recorta ni levanta.** La
  capa se muestra de sólo lectura con su `describe()`. Es la respuesta honesta a "esta pila
  se armó con algo más expresivo que este formulario", y deja la puerta abierta a un DSL de
  texto sin rehacer el builder.
- **Una sola condición no se envuelve en un `and` de un solo hijo.** Evalúa igual, pero el
  nodo suelto es el que se lee bien en la pila y el que vuelve idéntico del round-trip.
- **Los desplegables ofrecen los valores que la librería tiene, ordenados por uso.** Tipear
  a ciegas es exactamente cómo se termina con `techno` y `Techno` como dos tags distintos.

**Bloqueado en:** nada.
**Siguiente:** el `CollectionsWorkspace`.

**`ARQUITECTURA.md` no cambió en esta unidad.**

### 2026-10-21 — unidad 11: estabilización (sprint A) y rediseño visual
**Hecho:** auditoría completa en `PLAN_VERSION_FINAL.md`, y su sprint A:
- **Build distribuible:** el `.exe` usa el ffmpeg empaquetado (`core.config.ffmpeg_executable`
  + `_MEIPASS` al PATH), `numba`/`llvmlite` ya no se excluyen (librosa no carga sin
  ellos), UPX apagado, Inter y QtSvg en el spec.
- **Análisis:** el motor se chequea una vez; si no carga se avisa con un diálogo en vez de
  fallar track por track. No se encola dos veces el mismo track; el progreso cuenta sólo
  la corrida de librería.
- **SQLite:** las conexiones se cierran al salir del `with`, modo WAL y `busy_timeout`.
  `TrackCreatedEvent` llega a la UI por una señal Qt (antes tocaba widgets desde el pool).
- **Colecciones (UI):** agregar/editar capa (`dialogo.Accepted` fallaba en PySide6 6.11),
  redibujo tras Nueva/Duplicar/Renombrar, resultados viejos descartados por token, volver
  de un crate, editar no prende una capa apagada (`CollectionService.replace_layer`), el
  límite guardado acota la página, rangos abiertos y de fecha quedan de sólo lectura,
  paginar no recalcula conteos, apagado ordenado de workers.
- **Ajustes que no hacían nada:** la calidad del MP3 y las cookies ahora llegan a ffmpeg y
  a yt-dlp. Un MP3 a medias se borra tras un fallo (nunca uno que ya existía).
- **Log** con rotación (2 MB × 3) en INFO; `faulthandler` a `waveload_crash.log`.
- **Entorno:** `.venv` + `requirements.lock`; `WAVELOAD_DATA_DIR` para trabajar sobre copias.
- **Rediseño:** set de iconos SVG propio (`ui/theme/icons.py`) en lugar de emoji, Inter
  empaquetada con cifras tabulares, hoja de estilos que cubre todos los controles, shell
  con sidebar de alto completo, estados vacíos unificados (`WLEmptyState`), y Librería,
  Descargas, Colecciones, Grafo, Ajustes y diálogos rehechos. `preview_card.py` (código
  muerto) borrado. Se corrigió de paso el hitbox corrido 5 px en la vista previa.

578 tests en verde; `tools/smoke_collections_ui.py` ahora es hermético y recorre los
caminos reales de la UI.

**Bloqueado en:** nada. Falta probar el `.exe` en una Windows limpia (sprint F).
**Siguiente:** sprint C del plan (corrección musical: half/double-time, BPM float,
relación armónica simétrica) y las decisiones abiertas de la sección 5 del plan.

### 2026-10-21 — unidad 12: quitar pistas, archivos faltantes y menú contextual
**Hecho:** clic derecho sobre pistas en Librería y Colecciones (`ui/controllers/track_actions.py`):
escuchar, mostrar en el Explorador, volver a analizar, copiar artista y título o ruta,
ubicar un archivo movido, quitar de la librería (Supr) y quitar mandando el archivo a la
Papelera (Shift+Supr). `LibraryService` implementa `check_missing_files`, `relocate` y
`remove_tracks`; el repositorio suma `delete_many` (una transacción, en cascada) y
`update_audio_path`. La Papelera es `infrastructure/recycle_bin.py` (`SHFileOperationW`
con `FOF_ALLOWUNDO`): WaveLoad nunca borra un archivo de forma permanente. Las pistas sin
archivo se marcan en la tabla y se cuentan en el encabezado. 12 tests nuevos; 590 en verde.

**Decidido:**
- Si un archivo no se pudo mandar a la Papelera, su pista se queda en la librería y se
  avisa: quitarla igual dejaría el archivo en el disco sin que nada lo muestre.
- Ubicar un archivo movido conserva análisis, etiquetas y crates (no es quitar + importar).
- El reproductor suelta el archivo al detenerse; con el archivo abierto Windows no deja
  moverlo.

**Contexto:** el usuario vació la librería (844 pistas cuyos archivos ya no estaban en la
ruta guardada) con backup en `waveload_library.backup-20261021-142758.db`.
**Siguiente:** reubicar una carpeta entera de una vez (hoy es de a una pista) y el sprint C.

### 2026-10-21 — unidad 13: escuchar antes de descargar, fallidas visibles, reproductor
**Hecho (tres reportes del usuario probando la app):**
- **Escuchar antes de descargar:** botón de play sobre la miniatura de cada enlace válido
  en la vista previa (`PreviewDelegate.play_requested`). Antes sólo se podía desde el
  panel de detalles, que en Descargas está oculto: no había forma.
- **Fallidas:** un enlace que falla en la vista previa ya no se descarta en silencio al
  iniciar la tanda; entra como fallido. Los que fallan al validarse emiten `item_finished`
  y cuentan en el progreso (`DownloadManager._on_item_validated`); una tanda sin nada
  descargable termina en vez de quedar colgada. El resumen lista cada fallida con su
  motivo y permite copiar los enlaces. `friendly_error_message` limpia los códigos de
  color de yt-dlp y traduce copyright, no disponible, privado, edad, país, 403/429, etc.
- **Reproductor:** barra fija abajo (`ui/shell/player_bar.py`) con qué suena, play/pausa,
  posición, volumen (se recuerda) y cerrar. Espacio = play/pausa. Doble clic en una pista
  de la librería la reproduce.
- **Bug viejo encontrado al verificar:** `_on_batch_finished` leía `self.settings_page`,
  que `DownloadsWorkspace` nunca tuvo: "Abrir la carpeta al terminar" fallaba en cada tanda
  desde el primer commit.

600 tests en verde.

### 2026-10-22 — unidad 14: etiquetado manual y género del archivo
**Hecho:** clic derecho → "Etiquetas…" abre `TagEditorDialog` (género, mood, momento del
set, estado) para una o varias pistas: muestra en cuántas está cada etiqueta ("1/3"), un
clic la completa en todas, la cruz la saca. Submenús de un clic para momento y estado.
Columna "Género" en la tabla (también entra en la búsqueda) y fila "Etiquetas" en el
panel. Al crearse una pista se lee el Genre del archivo (`read_file_genres`, mutagen
"easy": MP3, FLAC, M4A) y se normaliza (`genres_from_file_values`: subgéneros de Beatport
entre paréntesis, separadores, sinónimos, ID3v1). Repositorio: `tags_for_tracks` (una
consulta por lista) y `edit_tags` (una transacción). El mapper recibe un proveedor de
tags, así librería, colecciones y grafo los muestran sin pedirlos por fila.
23 tests nuevos; 623 en verde.

**Decidido:**
- El género leído del archivo se guarda como `manual` (como prevé §4.7 para lo que se lee
  del archivo al importar) y sólo si la pista no tiene género: el usuario lo corrige o
  borra y nada automático lo reescribe.
- `normalize_value` quita acentos antes de slugificar ("Reggaetón" → `reggaeton`; antes
  quedaba `reggaet-n`). No había tags guardados con acentos, así que no cambió ninguna
  identidad existente.

**Dato:** las 87 pistas actuales son descargas de YouTube y ninguna trae Genre en el
archivo; para ellas el camino es el etiquetado manual.
**Siguiente:** recalibrar la energía (percentiles + guardar el RMS crudo).

### 2026-10-22 — unidad 15: gestión de colecciones, crates y mapa del grafo
**Hecho:**
- **Grafo:** sacar una pista del mapa con clic derecho en el nodo, Supr, o desde la
  lista y la línea de tiempo (`GraphWorkspace.remove_from_map`); antes sólo con un doble
  clic no explicado o vaciando el mapa.
- **Colecciones y crates:** clic derecho en las listas (renombrar F2, duplicar Ctrl+D,
  congelar, borrar Supr, nueva), "+" para crear crates, doble clic renombra. Un crate
  abierto se renombra, duplica y borra desde el encabezado como una colección.
- **Pistas → crates:** "Agregar a crate" en el menú de cualquier tabla de pistas (avisa
  si ya están) y "Nuevo crate con estas pistas…". En un crate abierto, Supr y "Quitar del
  crate" sacan del crate, nunca de la librería; en una colección Supr explica cómo
  excluir en vez de borrar (Shift+Supr sigue al camino normal, con confirmación).
- `CollectionService`: `create_crate`, `rename_crate`, `duplicate_crate`, `delete_crate`,
  `add_to_crate`, `remove_from_crate`. `TrackActions.attach` acepta acciones propias de
  cada pantalla y qué hace Supr ahí. 8 tests nuevos; 631 en verde.

### 2026-10-22 — unidad 16: interfaz adaptable al ancho
**Hecho:** la tabla de pistas reparte el ancho con `fit_columns` (pura, testeada): el
título nunca baja de 200 px, Artista y Género se reparten el sobrante y, si no entra
todo, se ocultan en orden Añadido → Género → Energía → miniatura → Tiempo → Tono. Sin
barra horizontal; Género no ocupa lugar si ninguna pista tiene. Globo con el texto
completo en título, artista y género. Grafo: barra compacta bajo 860/720 px, lista
izquierda flexible (240–300), título del set con prioridad y la ayuda en un globo.
Ventana mínima 1024×680 (antes 1280×760, más que una laptop 1080p al 125 %).
Verificado con capturas a escala 1,25 y ventana mínima con el panel abierto.
15 tests nuevos; 646 en verde.

### 2026-11-09 — unidad 17: descargas con calidad real y detector de calidad
**La causa:** la app forzaba `player_client: web, android, tv` en yt-dlp. Con eso YouTube
ofrece un solo formato de audio, el `18`: un video de 360p. Por eso todo lo descargado
decía 320 kbps y cortaba en 15–16 kHz. Medido sobre dos temas: formato 18 ≈ 16 kHz, AAC 140
≈ 16 kHz, **Opus 251 = 20 kHz**, y Opus pasado a MP3 320 conserva los 20 kHz.

**Hecho:**
- Descarga con los clientes por defecto (Opus 251); los forzados quedan sólo como segundo
  intento si el formato no está disponible. Vista previa y metadatos, igual. El resolver de
  la vista previa ya no puede elegir una storyboard (`vcodec none` sin audio).
- `core/audio_formats.py` y Ajustes → "Formato de las descargas": MP3, AIFF, FLAC, WAV. FLAC
  fijado en 16 bits (desde Opus FFmpeg escribía 24 y pesaba más que AIFF); WAV lleva un chunk
  ID3 con mutagen. `AssetType` suma `AUDIO_AIFF` y `AUDIO_M4A`.
- `services/quality_service.py`: corte de agudos en dos tramos, gana el mayor. Nuevo
  namespace derivado `quality` (`high` ≥ 19 kHz, `medium` ≥ 17, `low` el resto), columna
  `track_analysis.spectral_cutoff_hz` por migración idempotente. Se mide en cada análisis y,
  al arrancar, en segundo plano y con prioridad baja para lo que no se midió (0,18 s/pista).
- Interfaz: columna "Calidad", resumen en el encabezado, panel con "Calidad real" contra
  "El archivo dice"; `quality:low` filtrable en Colecciones.
- `load_audio`: decodifica con FFmpeg lo que libsndfile no lee. librosa 1.0 ya no trae
  audioread, así que importar un M4A fallaba al analizarlo. `audioread` salió del spec.
- Corregido: `failed_items` / `skipped_downloads` sólo existían tras iniciar una tanda desde
  la pantalla; una sesión recuperada fallaba al terminar.

**Decidido:** no se ofrece "original sin re-codificar" (cambia 6.3 del plan): el mejor audio
es Opus y Rekordbox y los CDJ no lo leen. El detector mide ancho de banda, no otros
artefactos: un tema lo-fi también da bajo, y eso sigue siendo cierto de lo que va a sonar.

**Verificado con una descarga real a AIFF** por el pipeline completo: mismo tema, de 15,8 a
20,0 kHz, analizado y etiquetado. 48 tests nuevos; 694 en verde.

**Dato:** las 87 pistas de la librería dan calidad baja: bajaron con el código viejo y hay
que volver a descargarlas para mejorarlas. El `.exe` sigue sin probarse en una PC limpia.
**Siguiente:** "Volver a descargar" desde el menú (a confirmar), recalibrar energía,
limpieza de títulos en lote.

### 2026-11-09 — unidad 18: volver a descargar en mejor calidad

**Hecho:**
- `services/redownload_service.py` y `workers/redownload_worker.py`: baja y convierte aparte,
  mide el archivo nuevo y el viejo, y reemplaza sólo si gana al menos 500 Hz. El viejo va a la
  Papelera; si no se puede mover, no cambia nada. La pista conserva etiquetas, crates y lugar
  en la librería, y se vuelve a analizar. Sin enlace (importadas) no se ofrece.
- Entradas: clic derecho y botón "Mejorar calidad (N)" en la Librería, con progreso y cancelar.
  Cancelar deja terminar lo que está en curso.
- `update_audio_path` acepta el tipo de asset, por si cambia el formato.
- La sesión de cookies ahora tiene dueños: la cola y esta tanda no se borran el archivo entre sí.

**Verificado:** dos pistas reales sobre una copia, de 15,8 y 15,0 kHz a 20,0 kHz, con BPM y tono
recalculados y la etiqueta manual intacta. Papelera simulada en esa prueba.

### 2026-11-09 — unidad 19: Descubrir, recomendaciones a partir de una canción

**Hecho:**
- Pantalla "Descubrir" (`ui/workspaces/discover_workspace.py`): se elige una canción con el
  buscador o con clic derecho → "Buscar parecidas". Izquierda, lo que mezcla de la librería por
  tono y BPM; clic en una sigue desde ahí. Derecha, temas nuevos para escuchar y descargar.
- `services/recommendation_service.py`: YouTube da la radio del tema (a las importadas se las
  busca primero); SoundCloud, una búsqueda por artista y título. Se filtran sets y previews, lo
  que ya está en la librería (por enlace o por nombre normalizado) y lo repetido. Cada búsqueda
  queda en memoria durante la sesión.
- `DownloadsWorkspace.enqueue`: suma temas sin pasar por el cuadro de enlaces; si hay una tanda
  en curso, salen al terminar. Lo pegado en el cuadro no se pierde.

**Decidido:**
- Spotify no está: cerró recomendaciones y datos de audio a apps nuevas desde el 27/11/2024, y
  el modo desarrollo pide cuenta Premium desde febrero de 2026. Tampoco deja bajar audio. Sus
  enlaces pegados en Descargas siguen funcionando. La pantalla lo aclara.
- En SoundCloud, los temas con DRM no se ofrecen ni se intenta saltear la protección. Sólo se
  sabe pidiendo cada tema, así que se consulta uno por uno antes de mostrarlo.

**Corregido al verificar:**
- La segunda tanda de una sesión emitía índices que no eran los de sus tarjetas: quedaban
  congeladas y el resumen daba cero descargas. Pasaba también con "Nueva tanda".
- La validación leía las cookies del navegador aunque estuvieran apagadas en Ajustes.

**Verificado en vivo:** búsqueda en 4 a 7 s, preescucha de las dos fuentes y descarga de un tema
de cada una hasta la librería. 90 tests nuevos entre las dos unidades; 784 en verde.

**Dato:** el tema de SoundCloud descargado midió 16,1 kHz (calidad baja) y el de YouTube 19,9 kHz.
Los resultados en línea no muestran BPM ni tono hasta bajarlos. El `.exe` sigue sin probarse en
una PC limpia.
**Siguiente:** BPM y tono de los candidatos antes de bajarlos, recalibrar energía, limpieza de
títulos en lote.

### 2026-11-09 — unidad 20: BPM y tono de temas en línea

**Hecho:** `services/stream_analysis_service.py` lee 45 s del stream (desde el segundo 30) y los
pasa por el mismo motor que la librería (`AnalysisService.analyze_samples`). Descubrir muestra
tono, BPM y cómo le queda a la canción elegida (`describe_match`); lo que no mezcla queda
atenuado. Dos análisis a la vez, de fondo; al cambiar de canción se descarta lo pendiente.
Resultados en memoria durante la sesión.

**Verificado en vivo:** 13 temas en 28 a 33 s, búsqueda incluida. Contra la librería: 132,0 / 132,0
y 134,6 / 135,0 BPM, mismo tono; en un tercero el tono dio distinto (2B / 6A). Es un pedazo del
tema: orienta, no reemplaza el análisis completo.

### 2026-11-09 — unidad 21: Consola de transiciones

**Hecho:**
- `services/mix_engine.py`: dos decks, crossfader de igual potencia, keylock (WSOLA), corte de
  graves, sync, nudge, mitad/doble tiempo y transiciones. Rampa: los dos decks van del tempo del
  que sale al del que entra, con cambio de graves a la mitad. Corte: 2 beats, sin tocar tempos.
  "Repetir" vuelve 8 beats antes de la entrada. Sin Qt: se prueba midiendo la señal.
- `services/beatgrid_service.py`: tempo y fase del bombo. Busca el tempo apilando golpes y ubica
  el ataque en el golpe promedio de todo el tema.
- `services/transition_advisor.py`: dice si subís o bajás, cuánto, si el tono choca y qué rampa
  conviene. Medidor: hasta 15 ms en fase, hasta 30 casi, más zapatean.
- `infrastructure/audio_output.py`: QAudioSink en hilo propio. Sin dependencias nuevas.
- `ui/workspaces/console_workspace.py`, `ui/widgets/deck_wave.py`. Se llega por la navegación, por
  clic derecho (deck A o B, o dos pistas seleccionadas) y desde Descubrir, también con temas sin
  descargar. Teclas Q y P. La Consola y el reproductor de abajo se callan entre sí.

**Decidido:** la onda en detalle se dibuja en beats, así las marcas de dos temas en fase quedan
alineadas sea cual sea su tempo. scipy se importa recién al cargar un deck: tarda más de un
segundo y no debe pesar al abrir la app.

**Corregido al verificar:**
- La primera grilla le erraba al golpe por decenas de milisegundos: medía la vibración del bombo.
- Mitad de tiempo: el factor estaba invertido en la velocidad, la alineación y la entrada.
- El corte de graves dejaba pasar casi la mitad a 60 Hz (restaba un pasabajos desfasado).
- El medidor marcaba falsos desfases al leer los decks mientras el hilo de audio los movía.
- El modo Corte cruzaba durante el largo elegido: con tempos distintos, eso zapatea.

**Verificado:** 105 tests nuevos; 889 en verde. Transición real de 129 a 155 BPM con la salida
de audio andando a volumen 0: 14,1 s reales y 14,1 s de audio, cero cortes, desfase de grilla
menor a 5 ms. Render: 0,34 ms de mediana y 1,46 ms el peor, con límite de 23 ms. Grillas sobre 30
temas reales: 29 con pulso claro; entre pares, 2 ms de mediana, 86 % dentro de 15 ms, peor 40 ms.

**Dato:** nadie escuchó esto todavía. Falta juzgar a oído cómo suena el keylock con saltos grandes
y si los umbrales del medidor y del consejo son los correctos. No se detecta el primer tiempo del
compás: "cada 4 beats" se cuenta desde la grilla, y la frase se acomoda eligiendo a mano el punto
de entrada. Una sola salida de audio: no hay preescucha por auriculares. Cada deck ocupa unos
150 MB por 7 minutos de tema. Algunos BPM guardados están corridos (161,2 contra 160 reales).
**Siguiente:** ajustar con lo que diga el oído, llevar el BPM preciso de la grilla a la librería,
detectar el primer tiempo del compás.

### 2026-11-09 — unidad 22: arrastrar a los decks, set del grafo en la Consola, hot cues y memorias

**Hecho:**
- `ui/widgets/console_browser.py`: lista dentro de la Consola con la librería, colecciones,
  crates o el set del grafo, y filtro. Se arrastra a un deck o a su onda; si se sueltan dos, el
  segundo va al otro deck. Doble clic carga en el deck libre y nunca pisa lo que está sonando.
  Reemplaza a los buscadores de cada deck (`LibraryPicker` queda para Descubrir).
- Grafo: botón "Armar en la Consola" en el panel del set, en el orden que se ve. La Consola
  recorre las transiciones con Anterior y Siguiente: el tema que quedó sonando sigue, y el
  próximo se carga en el otro deck. El que sale arranca en su última memoria o 64 beats antes del
  final. El consejo y el botón Mezclar siguen el sentido real (B a A, si corresponde).
- Cues: `domain/cues.py`, `storage/cue_repository.py` (tabla `track_cues`, migración idempotente,
  se borran con la pista), `services/cue_service.py`. Ocho hot cues y memorias sin límite, sobre el
  golpe más cercano. Hot cue vacío marca, lleno salta; clic derecho mueve o borra. La primera
  memoria es donde entra el tema. Se ven en las dos ondas.
- Con los decks en sync, saltar a un cue cae en la misma parte del beat: no rompe la fase.
- Exportar a rekordbox XML ahora lleva los cues (`POSITION_MARK`, `Num` -1 en las memorias).

**Decidido:** un tema en línea sólo guarda sus cues mientras está cargado, porque todavía no tiene
una pista en la librería; el deck lo avisa. El botón del grafo no se llama "Armar set" para no
confundirse con el que ya ordena el mapa.

**Verificado:** 50 tests nuevos; 939 en verde. Recorrido real sobre una copia
(volumen 0): mapa, Armar set, Consola, cues guardados en la base, mezcla en fase sin cortes,
Siguiente sin cortar lo que suena. Arrastre probado con eventos de Qt: arranca con el tema correcto
y el deck y la onda lo reciben.

**Dato:** falta probar con el mouse real, porque el arrastre del sistema no se puede simular. El
XML no se importó todavía en rekordbox. "Volver a descargar" reemplaza el archivo y los cues
pueden quedar corridos si el audio nuevo arranca distinto. El set del grafo no se guarda entre
sesiones.
**Siguiente:** lo que surja al usar la Consola a oído.

### 2026-11-09 — identidad visual nueva a partir del logo
**Hecho:** logo redibujado en vector (`ui/theme/brand.py`) desde el PNG original, que queda
en `brand/` junto con las copias en SVG. Paleta nueva en `colors.py`: negro, crema y lima,
medidos del logo. Ícono del .exe regenerado, dibujado a cada tamaño
(`tools/build_brand_assets.py`). El logo y el ícono de ventana se dibujan desde el código:
`ui/waveload_icon.png` se borró y ya no se empaqueta. Sacados los colores literales que
quedaban fuera del tema (teal viejo en grafo y etiquetas); los translúcidos se derivan con
`with_alpha`, y se eliminaron los alias con nombre de color (`PRIMARY_GREEN`, `NEON_GREEN`,
`TEXT_GREEN` y otros). 35 tests nuevos (`tests/test_brand.py`); 681 en verde.
Pruebas visuales: `tools/visual_check.py` compara 17 capturas (pantallas, estados de
descarga, diálogos, logo e ícono) con `tests/visual_baseline`. Es hermético: librería
sintética fija y `QSettings` en un archivo temporal. Validado con 5 corridas estables y 7
regresiones inyectadas, todas detectadas.

**Decidido:**
- El lima se reserva para la acción principal, lo activo, el progreso y el foco. Los datos
  que se repiten por fila van en crema: las barras de energía en lima le ganaban al botón.
- Un solo verde: `STATUS_VALID` es el lima. El estado siempre lleva también icono o texto.
- El rectángulo pálido de la banda lima es parte del diseño y se reproduce con su corte
  duro. El logo lleva ™ en lugar del ® del PNG original: la marca no está registrada.
- Las pruebas visuales van fuera de pytest, que sigue sin Qt. Tolerancia de 1 nivel por
  canal: con 12 no se detectaban cambios reales de tokens. Las referencias valen para esta
  plataforma; en otra máquina hay que regenerarlas y comparar a ojo.
- Inter sigue siendo la fuente de la interfaz. La palabra del logo es vector, no texto.

**Sin verificar:** el .exe no se recompiló con estos cambios.
**Pendiente:** conseguir el vector original del logo, si existe. Mientras tanto, la fuente
de verdad es la reconstrucción de `ui/theme/brand.py`.

### 2026-11-09 — unidad 23: empatar a mano, cues automáticos y guía

**Hecho:**
- Empate a mano. La onda en detalle se dibuja en tiempo real, igual para los dos decks, y se agarra
  con el mouse: arrastrar corre el tema, un clic lleva ese punto a la línea (con imán de 60 ms al
  golpe si el pulso es claro), la rueda ajusta de a 4 ms. Sonando, un corrimiento chico se hace
  acelerando o frenando un instante (`MixEngine.shift`, sin cortar el audio).
- "Tocar los dos" (o barra espaciadora en la Consola) arranca los dos en la misma porción de audio.
  Tempo con `−` y `+` de a 0,05 BPM y control de a 0,01 %. El mensaje dice cuál va más rápido y por
  cuántos BPM. Lo automático pasó a segundo plano: "Sincronizar" y "Mezcla automática".
- `services/auto_cue_service.py`: lee la estructura por los graves de cada compás y encuentra el
  primer tiempo del compás. "Cues automáticos" marca entrada, antes del drop, drops, quiebre y
  salida, siempre en los mismos botones (1 entrada, 2 drop, 3 quiebre, 4 segundo drop, 8 salida). No
  pisa lo marcado a mano, y "Quitar automáticos" saca sólo lo suyo. `track_cues` suma `label` y
  `origin` por migración. Las transiciones ahora entran en el uno real del compás.
- `ui/dialogs/console_guide_dialog.py`: guía con Empatar a mano, Memory cues, Hot cues y Cues
  automáticos, con los nombres de los botones. Un tema sin cues ofrece marcarlos o aprender, y cada
  botón explica para qué sirve su punto.

**Corregido al verificar:**
- La onda se dibujaba corrida respecto del audio: 200,45 puntos por segundo leídos como 200, unos
  68 ms a los 30 s y cada vez más. Con esto, un clic sobre un golpe caía en otro lado.
- La marca de beat quedaba en la subida de los graves, hasta 25 ms después del clic del bombo, y un
  cue le cortaba el ataque. Ahora va al arranque del golpe.
- Un tramo con pocos graves en la intro se tomaba como silencio, y corría entrada y drop.

**Decidido:** alinear por el arranque del golpe y no por los graves. Entre pares de temas (29 con
pulso claro), la diferencia típica de arranque baja de 17 a 5 ms, y la de graves sube de 2 a 12 ms.
Las cifras de la unidad 21 (2 ms, 86 % dentro de 15 ms) miraban sólo los graves. Con la medida de
arranque, 53 % queda dentro de 15 ms; esa medida se satura cuando hay otros sonidos sobre el golpe,
así que es una cota pobre. El resto se corrige a mano, que es lo que agrega esta unidad.

**Verificado:** 1037 tests en verde. Recorrido real con volumen 0: cues automáticos en temas reales,
clic en la onda, tocar los dos, afinar de 129 a 132 BPM, arrastrar hasta dejar la fase en 0 ms, sin
cortes. Estructura sobre 22 temas: las partes salen en 8, 16 y 32 compases casi siempre.

**Dato:** nadie escuchó esto todavía, y es lo que falta. La estructura se lee por la energía: falla
en temas sin bombo o con graves parejos. Un cue marcado antes de este cambio queda donde estaba,
hasta 25 ms después del arranque del golpe. Los cues automáticos sólo se generan al pedirlos, tema
por tema; no hay todavía marcado en lote para un set.
**Siguiente:** lo que diga el oído; marcar en lote los temas de un set.

### 2026-11-10 — unidad 24: empatar a mano sin saltos

**Problema (reportado):** al empatar a mano, un clic en la onda hacía que el tema "se pasara de
largo" y se trabara. **Causa medida:** no era rendimiento (dibujar 0,2 ms, evento de mouse 0,5 ms,
cero cortes de audio); sonando, cada clic saltaba al punto del clic (10 clics adelantaron el tema
~6 s, con un corte en cada uno), y el arrastre alcanzaba a la mano de a poco y seguía corriéndose
después de soltar.
**Hecho:** sonando, un clic ya no mueve el tema; se corre arrastrando, como un disco. El tema
alcanza a la mano en ~100 ms (puede ir de parado al doble mientras acomoda) y la onda se dibuja
ya en su lugar. Parado, el clic sigue llevando el punto a la línea. Ctrl + rueda: zoom.

### 2026-11-10 — unidad 25: análisis más fiable y energía recalibrada

**Hecho:**
- El análisis lee el tema entero: tres tramos (a los 15 s, al 30 % y al 55 %) proponen un tempo y
  gana el que mejor encaja con la grilla de todo el tema, si la grilla está segura (confianza ≥ 3);
  si no, queda la estimación de siempre. El BPM sale entero cuando lo es. El tono sale del cuerpo.
- Energía: volumen, densidad de golpes y brillo, guardados crudos en `track_analysis` y comparados
  contra la librería por percentiles (`services/energy_calibration_service.py`). Se recalibra al
  abrir y cuando termina un análisis, sin re-analizar.

**Medido sobre una copia de la librería (88 temas):** energía antes 18 % en 10 y media 7,4;
después repartida de 1 a 10, 6 % en 10, media 5,5. 26 BPM cambiaron ≥ 0,3: entre ellos
"Heads Will Roll" 86,9 → 132 (la grilla lo confirma con confianza 8,3) y "DRAMATIKA!" 161,2 → 160.
**Corregido al medir:** un solo tramo del cuerpo caía en quiebres y daba 2/3 del tempo ("Devotion"
128 → 85,3); con tres tramos ya no. Un edit sin pulso claro pasaba a un tempo dudoso: ahora no.
**Dato:** 5,2 s por tema (antes 2,9). Para que la librería tome esto hay que correr "Analizar
librería" una vez. 24 tonos cambiaron; no hay forma de verificarlos sin oírlos.

### 2026-11-10 — unidad 26: limpieza de nombres

`services/metadata_cleanup_service.py` (sobre el `filename_cleaner_service` que existía sin
interfaz). Botón "Limpiar nombres (N)" en la Librería con vista previa y casillas; cambia la
librería y, en MP3, los tags del archivo (no lo renombra). Las descargas nuevas entran limpias.
Sobre la librería propone 37 cambios. **Corregido al verificar:** cuatro reglas mal ("Tema (Mix) -
Artista", "Tema - German Remix", canales "- Topic", cola "** Classic…") y una que no era estable:
limpiar dos veces cambiaba otra vez. Hay una prueba de que limpiar dos veces da lo mismo.

### 2026-11-10 — unidad 27: conversor de formatos

Clic derecho → "Convertir a…": AIFF (CDJ), FLAC, WAV, MP3 320. Antes de convertir dice si gana,
pierde o sólo cambia el envase, y cuánto va a ocupar. Reemplazar (el viejo a la Papelera, se
conservan análisis, etiquetas, crates y cues) o copia aparte. Probado con FFmpeg real y con una
pista copiada: MP3 → AIFF en 0,6 s.

### 2026-11-10 — unidad 28: cues mejorados y preparación en lote

"Preparar para mezclar" (clic derecho en la Librería) y "Preparar el set" (Consola): afinan el BPM
con la grilla y marcan cues automáticos de muchos temas, sin tocar los manuales. En la Consola:
cada botón muestra el nombre de su cue, mantener apretado un cue o "Volver" con el deck parado lo
escucha y al soltar vuelve, y una opción marca cues solos al cargar un tema sin cues (se recuerda).
Sobre una copia: 3 temas en 6 s; afinó "DRAMATIKA!" 161,2 → 160 y "Toxic" 128,9 → 129.

### 2026-11-10 — unidad 29: el .exe

PyInstaller 6.22.3 (ahora en `requirements-dev.txt`). Se armó con `WaveLoad.spec` sin cambios:
254 MB, incluye FFmpeg y el plugin de audio de Qt. Probado en esta PC, con FFmpeg fuera del PATH y
una copia de la librería: arranca, migra la base, midió con el análisis empaquetado los 3 temas
que se dejaron sin medir, y cierra solo.
**Dato:** no es una PC limpia: esta máquina tiene Python y librerías del sistema que una nueva
puede no tener. Falta probarlo en otra computadora, y no se probó la Consola sonando desde el .exe.

### 2026-12-10 — unidad 30: analizador de tracklists

**Hecho:** pantalla "Tracklists" (`ui/workspaces/tracklist_workspace.py`), entre Descubrir y
Librería. Se pega el enlace de un set y muestra los temas, con número, minuto y sello. Marca lo que
ya está en la librería; lo demás se escucha o se baja ahí mismo (busca el tema en YouTube y lo manda
a la cola de Descargas). "Descargar los que faltan" lo hace en tanda. "Copiar" deja la lista en texto.
- `services/tracklist_service.py`: la lista sale, en orden, de 1001Tracklists (si el enlace es de
  ahí), los capítulos de YouTube, la descripción (YouTube, SoundCloud, Mixcloud), los comentarios
  destacados de YouTube y, por último, una búsqueda en 1001Tracklists con el título del set: si uno
  coincide bien se carga solo; si no, se ofrecen los parecidos para abrir.
- "Pegar tracklist": cualquier lista en texto, una línea por tema. Es la salida cuando
  1001Tracklists pide verificación.
- `services/set_recognition_service.py`: "Identificar escuchando". Toma 12 s por minuto del audio y
  los identifica con Shazam (`shazamio`), tres a la vez; los temas aparecen a medida que salen y se
  puede detener.

**Decidido:**
- 1001Tracklists muestra a veces un control de Cloudflare (Turnstile) a los programas: no se intenta
  saltear. Se avisa y se ofrece abrirlo en el navegador y pegar la lista.
- Mixcloud: su API pública devuelve el tracklist vacío y la web está detrás de Cloudflare. Sólo se
  usa la descripción.
- Shazam por `shazamio` no es una API oficial: puede limitar o dejar de andar. Es opcional; sin el
  paquete, el botón queda apagado y explica por qué. Si se quiere algo oficial, ACRCloud o AudD
  tienen API paga con clave.

**Verificado:** 74 tests nuevos (servicio, reconocimiento y pantalla), 1218 en verde en Linux. La
estructura de 1001Tracklists y su buscador se revisaron en vivo con el navegador; el código se
probó sin red, con páginas recortadas de las reales.
**Falta:** probarlo en vivo en esta PC (YouTube, SoundCloud, Mixcloud, 1001Tracklists y Shazam), y
sumar la pantalla a `tools/visual_check.py`.
**Siguiente:** lo que salga de esa prueba.
