# Causas judiciales de diputados: fuentes y modelo de datos (propuesta)

Estado: borrador para revisión. No se ha cargado ningún dato real ni se ha tocado el código.

## 1. Principios

1. **Cada dato cita y enlaza su fuente.** Nada se publica sin al menos un enlace verificable.
2. **El estado procesal es lo central.** Investigación, formalización, acusación, sobreseimiento, absolución y condena son cosas distintas, y la app las muestra distintas (color, texto y agrupación).
3. **Acusación no es condena.** Lenguaje neutro ("investigado por presunto…", "formalizado por…"), nunca "culpable" mientras no haya sentencia condenatoria firme. Aviso fijo de presunción de inocencia en la pantalla.
4. **Lo que termina a favor del diputado también se muestra** (sobreseimiento, absolución, desafuero rechazado), con el mismo peso visual que lo demás.
5. **Carga curada, no automática.** Ninguna fuente permite una carga masiva legítima, y aquí un error daña a una persona real. Cada caso lo prepara Claude, lo revisa Gabriel y recién ahí se publica.
6. **No se evaden protecciones anti-bot** (OJV, camara.cl). Solo lectura manual o fuentes abiertas.
7. **Sin rankings ni conteos comparativos** de "diputados con más causas": mezclaría querellas sin mérito con condenas.

## 2. Fuentes

### Oficiales (respaldan el estado procesal)

| Fuente | Qué aporta | Acceso | Uso propuesto |
|---|---|---|---|
| **Poder Judicial, Consulta Unificada de Causas / Oficina Judicial Virtual** (oficinajudicialvirtual.pjud.cl) | Rol/RIT/RUC, tribunal, estado y resoluciones de causas públicas | Web para personas, sin API pública; causas reservadas requieren ClaveÚnica | Verificación **manual** de cada caso. Se guarda el rol y el tribunal para que cualquiera lo verifique. No automatizar. |
| **Desafueros** (Cortes de Apelaciones y Corte Suprema) | Solicitud, aprobación o rechazo del desafuero (art. 61 de la Constitución: un diputado no puede ser acusado ni privado de libertad sin que la Corte de Apelaciones lo autorice) | Consulta de causas + noticias y fallos en pjud.cl | Fuente principal para la etapa penal de un diputado en ejercicio. |
| **Fiscalía de Chile** (fiscaliadechile.cl, comunicados) | Formalizaciones, solicitudes de desafuero, acusaciones, salidas alternativas | Web pública | Respaldo de etapas de investigación. |
| **Consejo de Defensa del Estado** (cde.cl) | Querellas del Estado en casos de corrupción o fraude al fisco | Web pública | Respaldo de querellas. |
| **Tribunal Constitucional** (tribunalconstitucional.cl) | Requerimientos de cesación en el cargo (art. 60) e inhabilidades | Sentencias públicas | Categoría propia, no penal. |
| **SERVEL** | Procedimientos sancionatorios por gasto electoral (Ley 19.884), multas | Resoluciones en Transparencia Activa; no hay listado consolidado | Categoría "electoral/administrativa", nunca mezclada con lo penal. |
| **TRICEL** (tribunalcalificador.cl) | Reclamaciones contra sanciones del SERVEL, causas electorales | Sentencias públicas | Respaldo del resultado final de lo electoral. |
| **Contraloría** (contraloria.cl, dictámenes y Juzgado de Cuentas) | Sumarios y reparos de cargos públicos anteriores (alcalde, funcionario) | Buscador público | Prioridad baja: la Cámara no está bajo su fiscalización ordinaria. Solo si el hecho es relevante. |
| **Comisión de Ética de la Cámara** | Sanciones internas | camara.cl bloquea clientes automáticos | Fuera de la primera versión, o solo manual con enlace. |

### Prensa (descubrir casos y complementar)

CIPER, BioBioChile, La Tercera, Emol, El Mostrador, T13/24 Horas, Ex-Ante, y Fast Check CL para desmentidos. La prensa sirve para **encontrar** casos y para contexto; el **estado** debe respaldarse con fuente oficial siempre que exista. Un caso con solo prensa necesita dos medios independientes y se marca "sin confirmación oficial". Una **condena** solo se publica con fuente oficial.

### No se usan

Redes sociales, Wikipedia (como fuente del estado), denuncias sin acción judicial, blogs, sitios que agregan antecedentes sin citar, causas reservadas, de familia o laborales.

## 3. Alcance de la primera versión

- Causas **penales** donde el diputado es investigado, querellado, formalizado o acusado, incluidos los desafueros.
- **Sanciones electorales** del SERVEL/TRICEL contra el diputado como candidato.
- **Requerimientos ante el Tribunal Constitucional** de cesación en el cargo.
- Diputados en ejercicio. Decidido (28-11-2026): se muestran los casos cerrados sin condena; los hechos anteriores al cargo solo si la causa siguió abierta o se resolvió durante el período; y los casos de un período parlamentario anterior del mismo diputado se muestran igual, porque son de su función parlamentaria. También decidido (28-11-2026): un caso sin fuente oficial se puede publicar si lo respaldan al menos dos medios distintos; la app lo marca «sin confirmación oficial». Las condenas y sanciones siguen exigiendo fuente oficial.
- Se excluyen: causas civiles entre privados, de familia, laborales, y causas en que el diputado es solo querellante o víctima.

## 4. Modelo de datos

### `causas` (un asunto por diputado; si un mismo caso involucra a varios diputados, una fila por cada uno)

| Campo | Tipo | Nota |
|---|---|---|
| id | int | |
| parliamentarian_id | FK parliamentarians | |
| ambito | enum | `penal` · `electoral` · `constitucional` · `administrativo` · `etica` |
| titulo | str(200) | Neutro: "Investigación por presunto fraude al fisco (caso X)" |
| resumen | text ≤ 500 | Hechos según la fuente, en condicional; sin adjetivos |
| delitos_o_materia | str | Tal como lo califica la fuente oficial ("presunto cohecho") |
| rol_del_diputado | enum | `investigado` · `querellado` · `formalizado` · `acusado` · `requerido` · `sancionado` |
| estado | enum | ver abajo |
| sentencia_firme | bool | Solo aplica a `condenado`, `absuelto`, `sobreseido` |
| tribunal | str | p. ej. "Corte de Apelaciones de Santiago" |
| rol_causa | str | ROL / RIT / RUC, para verificar en la OJV |
| fecha_inicio | date | Primera actuación conocida |
| fecha_estado | date | Fecha en que se alcanzó el estado actual |
| hechos_anteriores_al_cargo | bool | |
| verificado_at | date | Última vez que alguien revisó el estado en la fuente |
| publicado | bool | false hasta la revisión humana |
| revisado_por | str | Quién aprobó la publicación |
| created_at, updated_at | timestamp | |

**Estados** y cómo los agrupa la app:

| Grupo en la app | Estados |
|---|---|
| **En curso** (gris/ámbar) | `denuncia_o_querella`, `investigacion`, `desafuero_solicitado`, `desafuero_aprobado`, `formalizado`, `acusado`, `en_juicio`, `procedimiento_sancionatorio`, `recurso_pendiente` |
| **Terminó sin condena** (verde) | `desafuero_rechazado`, `sobreseido`, `absuelto`, `archivado`, `no_perseverar`, `requerimiento_rechazado` |
| **Salida alternativa** (azul; no es condena) | `suspension_condicional`, `acuerdo_reparatorio` |
| **Condena o sanción** (rojo) | `condenado`, `sancion_administrativa`, `cesado_en_el_cargo` (con `sentencia_firme` explícito: "condena no firme, apelada" se muestra aparte) |

### `causa_fuentes`

| Campo | Tipo | Nota |
|---|---|---|
| id, causa_id | | |
| url | str | Enlace directo |
| archivo_url | str | Copia en web.archive.org, por si el enlace cambia |
| emisor | str | "Poder Judicial", "Fiscalía", "CIPER"… |
| tipo | enum | `oficial` · `prensa` |
| titulo | str | Título del documento o nota |
| fecha_publicacion | date | |
| respalda | str | Qué afirma: "formalización del 12-03-2025" |

### `causa_eventos` (línea de tiempo)

`id, causa_id, fecha, estado, descripcion, fuente_id`. Cada cambio de estado queda con su fuente, y la app muestra la historia completa.

### Reglas de validación (en el esquema de carga)

- Al menos una fuente, y si `estado` es de condena o sanción, al menos una `oficial`.
- Si no hay fuente oficial, al menos dos de prensa de emisores distintos, y la app muestra "sin confirmación oficial".
- `sentencia_firme` obligatorio en estados terminales.
- `verificado_at` de más de 90 días → la app muestra "estado verificado al DD/MM/AAAA" en vez de presentarlo como actual.

## 5. API (solo se agrega; no cambia nada existente)

- `GET /parlamentarios/{id}/causas` → lista de causas publicadas con fuentes y eventos, más un texto fijo `aviso` ("La información proviene de las fuentes citadas. Una investigación o acusación no significa culpabilidad…").
- `ParliamentarianDetail` gana un campo **opcional** `causas: {en_curso, terminadas_sin_condena, condenas}` (conteos por grupo) para que la ficha sepa si mostrar la sección. La app publicada lo ignora.
- `PUT /admin/causas/{id}` y `DELETE` (admin), con el mismo flujo que los resúmenes: JSON en `deploy/causas/<parlamentario_id>.json`, revisado y luego subido.
- Un canal de **corrección**: el reporte existente o un correo, para que el propio diputado o cualquiera pida corregir un dato, con compromiso de revisión.

## 6. Flujo de carga

1. Claude busca casos en prensa reputada y en comunicados oficiales, por diputado.
2. Para cada caso, busca el respaldo oficial (Fiscalía, pjud.cl, TC, SERVEL) y anota rol y tribunal.
3. Escribe el JSON con `publicado: false`.
4. Gabriel revisa caso por caso (texto, estado, fuentes) y aprueba.
5. Se sube; una tarea periódica recuerda reverificar los casos en curso cada 90 días.

## 7. Riesgos

- **Datos personales:** la información sobre causas penales es dato sensible. La nueva Ley 21.719 de protección de datos entra en vigencia en diciembre de 2026. Conviene que un abogado revise el alcance antes de publicar. Mitigan: solo autoridades en ejercicio, solo información pública, relación con el interés público y canal de corrección.
- **Desactualización:** un caso que avanzó (p. ej. sobreseído) y la app sigue diciendo "formalizado". Mitiga `verificado_at` visible.
- **Homónimos:** confirmar identidad con el rol de la causa y la fuente oficial, nunca solo por nombre.
