# Qué falta para elegir la grabación correcta

12 de diciembre de 2026 · Árbol de trabajo sobre `7655e37`, incluidos los cambios locales · [Propuesta inicial](REVISION_SELECCION.md) · [Evaluación anterior](PRUEBAS_SELECCION.md)

**Prioridad inmediata.** Diferenciar ediciones que comparten título e intérprete. Después, comprobar el papel de cada artista y exigir a la huella acústica la misma compatibilidad de versión que al buscador. Los tres problemas permiten aceptar una grabación con datos insuficientes.

## El caso de Marcos Witt tiene dos resultados distintos

El caso original de «De Gloria En Gloria» ya pasa. La publicación `0O2XfbxNIPc` solo coincide por el alias y se descarta incluso sin la regla de rechazo del usuario. Frente a ella, `E_ryat31qT8` gana en ambos órdenes. Si únicamente aparece la primera, el selector se abstiene.

Amplié la prueba con metadatos de cinco publicaciones del catálogo local. Mantuve el mismo ID de artista, sin especificar álbum, idioma ni duración de referencia. Simulé valoraciones iguales de título e intérprete para aislar las decisiones del programa. Probé los 24 órdenes de las cuatro publicaciones admitidas.

| Publicación | Álbum | Año | Duración | Heurística | Veces elegida |
|---|---|---:|---:|---:|---:|
| [E_ryat31qT8](https://www.youtube.com/watch?v=E_ryat31qT8) | Tú y Yo (En Vivo) | 1991 | 234 s | 260 | 6 |
| [ZcfuYKWpM0Q](https://www.youtube.com/watch?v=ZcfuYKWpM0Q) | Tú y Yo (Japonés) | 1997 | 234 s | 260 | 6 |
| [qTZKjZdA0JE](https://www.youtube.com/watch?v=qTZKjZdA0JE) | Instrumento de Adoración III | 1991 | 235 s | 260 | 6 |
| [TZNm3f63h8A](https://www.youtube.com/watch?v=TZNm3f63h8A) | Lo Mejor de Marcos Witt I | 1994 | 148 s | 260 | 6 |
| [weT0GESfRbk](https://www.youtube.com/watch?v=weT0GESfRbk) | Lo Mejor de Instrumentales | 1998 | 244 s | Descartada por álbum | Fuera de la prueba |

Con las cinco filas en el orden de la tabla gana la de 234 s de *Tú y Yo*. Al invertirlas gana la de 148 s. Las cuatro elegibles reciben 0,992. Solo se hacen ocho preguntas, todas de título e intérprete. La prueba termina en la selección. La [verificación posterior](../../ytdl_core/core.py#L1647) puede intervenir ante el empate según la configuración. El resultado demuestra sensibilidad al orden y deja abierta la identidad del audio de cada publicación.

## Balance de las propuestas iniciales

| Área | Estado comprobado | Qué queda |
|---|---|---|
| Concurrencia y duplicados | Corregidos los fallos reproducidos con un hilo y con IDs repetidos. [Búsqueda](../../ytdl_core/search.py#L496) | Mantener casos de regresión con fuentes lentas y fallos parciales. |
| Variantes y Reciprocal Rank Fusion | [Reparto por consulta](../../ytdl_core/search.py#L308) de 7/7/6 en la prueba que daba 10/10/0. | Recalcular votos entre rondas y validar el parámetro k con resultados etiquetados. |
| Coincidencia de título | El exacto gana 77/77 pares adversos de 1.905 títulos, frente a 5/77 al principio. Se corrigieron cortes de palabras y filtros por categoría. | La [frecuencia de palabras](../../ytdl_core/matching.py#L107) depende de los candidatos devueltos. Compararla con frecuencias por repertorio del artista. |
| Catálogos | Se contrastan [pistas y créditos](../../ytdl_core/search.py#L402), se identifica la fuente y se filtran [referencias incompatibles](../../ytdl_core/core.py#L1464). Hay reglas opcionales de álbum, idioma e ID. | Extender el uso de IDs y roles de la búsqueda profunda a la selección normal. |
| Canales y vetos | El caso de «Barak Fans» y los [vetos explícitos](../../ytdl_core/core.py#L1555) tienen protección. La [confianza por canal y artista](../../ytdl_core/channels.py#L174) usa suavizado bayesiano. | Separar al intérprete del editor y conservar correcciones tras sustituir el archivo. Documentar las diferencias de respaldo entre proveedores ante errores técnicos. |
| Preguntas y puntuación | [Contrato v4](../../ytdl_core/recording.py#L40) con 8 a 17 preguntas para cuatro candidatos por ejecución. La bonificación de ordenación ya queda fuera de la puntuación de 0 a 1. | Activar preguntas ante discrepancias entre publicaciones, exigir evidencia para desempatar y calibrar los porcentajes. |
| Verificación según riesgo | Hay comprobación adaptativa y captura de ID de grabación. | Resolver conflictos de versión y entre coincidencias de AcoustID. |
| Ranking supervisado | Hay [entrenamiento logístico](../../tools/train_selection.py) y [aplicación opcional de pesos](../../ytdl_core/learned.py), probados con datos sintéticos. | Reunir etiquetas independientes, calibrar y comparar con la heurística. Los árboles quedan como experimento posterior. |
| Rendimiento | La [medición anterior](PRUEBAS_SELECCION.md) dio 1,01 ms de mediana al ordenar 40 candidatos. | Conservar Python y medir búsqueda, cola, inferencia y audio por separado antes de plantear Rust. |

## Cambios propuestos en orden de riesgo

### 1. Distinguir ediciones antes de elegir

La [normalización](../../ytdl_core/utils.py#L154) descarta los caracteres japoneses. La [comparación de título](../../ytdl_core/matching.py#L113) puede borrar el alias al quedar una coincidencia exacta. El [desempate](../../ytdl_core/recording.py#L220) se omite si coinciden título normalizado e IDs de artista, aunque cambien el álbum, el año o la duración. Cuando se consulta al modelo, dos respuestas débiles para A y B también pueden dejar A como ganadora si «ninguna» y «desconocido» quedan individualmente por debajo de 0,5.

- Conservar texto Unicode y alias originales, además de una clave para búsqueda flexible. Distinguir una reedición de la misma grabación de una interpretación diferente mediante IDs de grabación y referencias fiables.
- Comparar los finalistas antes de decidir qué preguntar. Un cambio de escritura o álbum justifica comprobar el idioma. Por sí solo no identifica el idioma cantado. Una duración distinta puede sugerir un recorte, sin establecer qué edición pidió el usuario.
- Si existe una referencia fiable, priorizarla. Ante discrepancias relevantes sin resolver, ampliar la búsqueda o pedir revisión. Evitar seleccionar por posición o fijar un ID universal para la canción.

**Criterio de aceptación.** En los 24 órdenes, elegir la misma edición con referencia explícita y abstenerse ante conflictos irresolubles sin referencia. Repetir sin huella, con huella inconclusa y con un reemplazo. Incluir una reedición válida y un título bilingüe legítimo.

### 2. Comprobar quién canta y qué colaboración se pidió

La [heurística](../../ytdl_core/matching.py#L126) considera suficiente que el artista aparezca en cualquier lugar de los créditos. Ese indicador puede evitar el [veto por intérprete desconocido](../../ytdl_core/recording.py#L105). En la prueba sintética con los créditos «Otra Voz, Marcos Witt», el modelo simulado devuelve «desconocido» y el selector aprueba con 0,842. Al pedir un invitado concreto, un invitado diferente y la ausencia de invitado empatan a 255 puntos.

Separar intérprete principal, coautoría vocal, invitado, compositor y canal. Conservar los créditos solicitados al limpiar el título. Tratar la ausencia de datos y la contradicción explícita de forma distinta. El orden de los nombres es una pista insuficiente para descartar un dúo.

**Criterio de aceptación.** Cubrir solista, dúo, invitado solicitado, invitado incorrecto, compositor sin voz y canal de fans. Una mención secundaria con voz principal desconocida debe requerir más evidencia.

### 3. Impedir que una huella valide otra versión

El [comparador de AcoustID](../../ytdl_core/fingerprint.py#L240) acepta la primera coincidencia que supera los mínimos de confianza y similitud textual. Con respuestas simuladas acepta tanto «De Gloria En Gloria (Pista)» como «De Gloria En Gloria (Remix)» con 0,98. También acepta un resultado compatible de 0,85 tras encontrar otro incompatible de 0,99.

Evaluar todas las coincidencias relevantes, comparar el ID de grabación con la referencia cuando exista y aplicar las restricciones de intérprete y versión a cada una. Propagar el ID directamente aunque la caché esté desactivada. Un conflicto pendiente de revisión debe quedar fuera del aprendizaje de confianza.

**Criterio de aceptación.** Rechazar una pista incompatible, admitirla si se solicitó expresamente y resolver igual los resultados contradictorios en ambos órdenes. Una huella ausente debe permanecer como evidencia desconocida.

### 4. Mejorar las preguntas y medir las falsas aceptaciones

Mantendría las dos preguntas básicas. Añadiría las siguientes cuando aparezcan discrepancias, enviando los datos explícitos de la petición y de las publicaciones.

| Señal | Pregunta propuesta | Respuestas útiles |
|---|---|---|
| Varios créditos | ¿Qué papel tiene el artista solicitado en esta grabación? | Principal, coprincipal, invitado, solo autor o editor, otro intérprete, desconocido |
| Idioma o escritura diferentes | ¿Qué evidencia hay sobre el idioma de la interpretación? | Idioma pedido, adaptación, bilingüe, solo alias traducido, insuficiente |
| Álbum o duración divergentes | ¿Qué rasgo de la edición está documentado? | Estudio, directo, pista, mezcla, recorte, popurrí, desconocido. Admitir varios rasgos compatibles. |
| Finalistas incompatibles | ¿Qué grabación satisface los datos explícitos de la petición? | A, B, ambas equivalentes, ninguna, evidencia insuficiente |

Separar «ninguna» de «evidencia insuficiente» para decidir entre buscar más y revisar. Medir el coste de cada pregunta adicional. No atribuir al modelo de texto capacidad de reconocer una voz.

Una respuesta simulada de 0,25 para el título basta para alcanzar 0,70 con artista y similitud textual máximos. El mínimo de título es 0,22 y el umbral global predeterminado es 0,35. Medir el efecto de cambiarlos antes de elevarlos. La [interfaz](../../ytdl_core/cli/rich_ui.py#L664) todavía presenta la puntuación como porcentaje. Mostrar puntos hasta disponer de una probabilidad calibrada y marcar la estabilidad como desconocida si solo hubo una ejecución.

### 5. Completar la fusión, la revisión y la evaluación

- **Fusión.** Dos consultas independientes en rondas distintas, ambas con el mismo video en primer lugar, conservan dos apariciones y un valor de 1/31. Con fusión global correspondería 2/31. Recalcular desde las posiciones por familia de consulta, contando una sola vez variantes equivalentes. Comparar k de 10, 30 y 60 sobre las mismas listas sin recortar.
- **Revisión.** La [cola](../../ytdl_core/cli/review.py#L67) depende de archivos locales sin verificar. Incluir abstenciones sin archivo y conflictos posteriores. Separar aceptación humana de huella positiva en el [registro](../../ytdl_core/cli/review.py#L345). Conservar el rechazo anterior aunque cambie el archivo activo.
- **Trazabilidad.** Vincular en un mismo historial por petición los candidatos, proveedor, contrato, vetos, selección inicial, reemplazo final y corrección humana. Los [datos de calibración](../../ytdl_core/core.py#L1845) se generan antes de conocer el resultado final.
- **Validación.** La evaluación previa con Decider 2B llevó tres de once peticiones al modelo y solo una tenía respuesta de referencia. Usar [capturas idénticas](../../tools/replay_selection.py) con varios IDs aceptables, ninguno o etiqueta desconocida. Separar artistas entre entrenamiento, calibración y prueba. Un título verificado en el catálogo no identifica automáticamente un video correcto.
- **Decisión de despliegue.** Comparar heurística, contrato anterior y v4 con Decider, Kev y Jev reales. Medir errores por cada 100 selecciones automáticas a igual cobertura, presencia de una respuesta válida entre los primeros 4 y 20, acierto en primera posición, revisiones y latencia p95. Incluir casos sin candidato correcto. Evaluar el ranking aprendido solo cuando haya suficientes positivos y negativos revisados.

## Cómo reproducir la revisión

Desde la raíz del proyecto en PowerShell.

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest -q
.venv\Scripts\python.exe -X utf8 -m tools.audit_selection
.venv\Scripts\python.exe -X utf8 -m tools.audit_selection_gaps
```

Pasaron **825 pruebas existentes**. El [nuevo diagnóstico](../../tools/audit_selection_gaps.py) imprime los resultados observados y permite volver a medirlos tras un cambio. Usa el código real de clasificación con respuestas simuladas de Jev y datos de prueba de AcoustID. Los metadatos del ejemplo de catálogo quedaron incluidos para repetirlo sin red. Los casos de invitados y umbrales son sintéticos. No se ejecutó inferencia nueva con modelos reales ni se descargó o escuchó audio en esta revisión.
