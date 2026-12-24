# Cómo elegir la grabación correcta

> Auditoría previa a los cambios. Consulta [la implementación y las pruebas posteriores](PRUEBAS_SELECCION.md) para conocer el comportamiento actual.

Revisión de `537b19a` · 12 de diciembre de 2026 · [Diagnóstico reproducible](../../tools/audit_selection.py)

**Prioridad**. Separar la obra, quién la interpreta y qué edición se pide. La popularidad o el historial del canal solo deberían ordenar grabaciones compatibles. Si hay evidencia de otra versión y no aparece una alternativa fiable, conviene dejar el caso en revisión. Esta es la preferencia que infiero de la corrección sobre Marcos Witt.

## Caso real · Marcos Witt, «De Gloria En Gloria»

El hash BLAKE2b del MP3 coincide con el registro local. La etiqueta de origen conserva el ID `0O2XfbxNIPc`, el álbum es *Você e Eu* y el audio dura 234,17 s. El nombre de archivo y el campo de artista muestran lo pedido. Por sí solos no sirven para verificar lo que se escucha.

- [La publicación descargada](https://www.youtube.com/watch?v=0O2XfbxNIPc) se titula «De Glória em Glória (De Gloria en Gloria)». CanZion acredita a Marcos Witt en YouTube. [Apple Music cataloga *Você E Eu – Ao Vivo*](https://music.apple.com/us/album/voc%C3%AA-e-eu-ao-vivo/17399258) bajo Adhemar de Campos. Hay un conflicto de créditos. No identifiqué la voz de forma independiente.
- [La publicación de *Tú y Yo* de 1991](https://www.youtube.com/watch?v=E_ryat31qT8) tiene el título en español y coincide con el bloque de temas de [song.json](../../song.json#L201). Es la candidata que usaría como referencia. [*Instrumento de Adoración III*](https://music.apple.com/us/song/1584410334) también contiene una grabación con ese nombre. Si importa una edición concreta, conviene admitir álbum o ID como dato opcional.
- El registro indica 29 candidatos clasificados, método `decider`, dos ejecuciones, 216 puntos heurísticos (140 de coincidencia, 25 de canal y 51 de confianza previa), ninguna puerta fallida, sin revisión y sin coincidencia AcoustID. Usaba la pregunta antigua `identity`. El código actual ya separa `song` y `artist`. El historial solo guarda al ganador, así que desconocemos si la edición española llegó a competir y en qué posición.

**Reproducción actual.** Fijé canal, fuente y duración por igual, sin bonificación de historial. El título solicitado aparece entero entre paréntesis. Por eso `token_set_ratio` da 100 a ambos y la heurística da 165 a ambos. El orden de entrada determina el ganador. La similitud del texto completo da 65,5 frente a 100.

| Candidatos, en orden | Heurística actual | Prototipo del diagnóstico |
|---|---|---|
| Portugués, español | Portugués | Español |
| Español, portugués | Español | Español |
| Solo portugués | Portugués | Revisión |

El prototipo detecta un subtítulo entre paréntesis idéntico a la petición con un título principal distinto. Es una señal de ambigüedad. Un alias legítimo también puede tener esta forma. En producción comprobaría idioma, créditos y álbum antes de decidir. Aplicaría la comprobación al ganador, a los reemplazos y al plan alternativo tras un fallo del modelo. Guardaría el rechazo del usuario por **petición y video**, con posibilidad de corregirlo. Ese mismo video podría ser válido al pedir la edición portuguesa.

## Qué corregir primero

| Prioridad | Hallazgo comprobado | Cambio y prueba de aceptación |
|---|---|---|
| 1 | [Búsqueda anidada](../../ytdl_core/search.py#L588). Una tarea envía variantes al mismo grupo de hilos y espera su resultado. Con un hilo, fuentes simuladas y sin caché, la prueba excedió 5 s. Con dos terminó. El [lote](../../ytdl_core/core.py#L657) comparte ese grupo. | Enviar las consultas individuales desde el coordinador. Ninguna tarea del grupo debe esperar a otra del mismo grupo. Probar dos canciones, un hilo de búsqueda, sin red y con tiempo límite. |
| 1 | [Duplicados](../../ytdl_core/search.py#L485). Guarda la posición de un ID antes de descartar una firma repetida. Si A y B tienen igual título, canal y duración, A–B–B lanza `IndexError`. A–B–C–B suma el voto a C. | Indexar solo filas insertadas. Unir por plataforma e ID, agrupando YouTube y YouTube Music por ID de video. Conservar IDs distintos como alternativas aunque coincidan los textos. Contar fuentes únicas. |
| 1 | [Protección determinista](../../ytdl_core/decision_questions.py#L483). «Barak Fans» se considera canal del artista. Con título exacto y respuestas simuladas de 0,01 en las cuatro puertas, [se borran los vetos](../../ytdl_core/jev.py#L365). | Exigir ID de artista o canal validado. Conservar los motivos originales. Un conflicto de intérprete, idioma o versión obliga a contrastar o revisar incluso en un canal oficial. |
| 1 | [Política de respaldo](../../ytdl_core/core.py#L1486). Kev y Jev pueden recuperar una fila vetada si supera el mínimo heurístico. Decider sigue otra política. El caso de Marcos Witt fue una aprobación directa. | Diferenciar error técnico, evidencia insuficiente y contradicción explícita. Ante contradicción, ampliar búsqueda o revisar. Probar las tres situaciones con cada proveedor. |
| 2 | [Corte por orden](../../ytdl_core/search.py#L305). Con tres consultas de diez IDs distintos y límite de veinte quedaron 10, 10 y 0. Las búsquedas canónicas se añaden al final. | Reservar un cupo por consulta y fusionar antes de recortar. El primer resultado de la tercera debe poder entrar aunque las anteriores estén llenas. |
| 2 | [Catálogo](../../ytdl_core/search.py#L400). Se elige una sola pista de hasta tres álbumes por similitud de título. Se etiqueta como `itunes` aunque viene de YouTube Music. [La referencia](../../ytdl_core/core.py#L1412) puede seguir pasando metadatos de MusicBrainz descartados para duración. | Validar lanzamiento, créditos y versión antes de puntuar. Conservar álbum, ID, año y fuente reales. Propagar únicamente campos validados. Comprobar el mismo problema en [la lista de pistas](../../ytdl_core/metadata.py#L426). |
| 2 | [Filtro de términos](../../ytdl_core/scorer.py#L141). Pedir «Remix» desactiva también el rechazo de «Karaoke». [La limpieza](../../ytdl_core/utils.py#L175) corta «With or Without You» a vacío y «Left Behind» a «Le». | Comparar por categorías solicitadas. Detectar créditos solo con separadores válidos y límites de palabra. Mantener siempre el texto original. |

## Búsqueda y puntuación propuestas

1. **Recuperar primero.** Buscar en paralelo por artista y título exacto, catálogo y canal conocido. Si hay contradicción, empate o baja cobertura, ampliar con título canónico, álbum y variantes. Conservar el origen, la consulta y la posición de cada resultado. Registrar fallos de red aparte de búsquedas vacías para evitar [cachear errores durante seis horas](../../ytdl_core/search.py#L648).
2. **Fusionar listas.** Comparar un reparto por turnos con [Reciprocal Rank Fusion](https://cormack.uwaterloo.ca/cormacksigir09-rrf.pdf). Sumar `1 / (k + posición)` por lista, usando posiciones desde 1. Probar 10, 30 y 60 para k. Limitar votos repetidos de consultas casi idénticas. Medir cuántas veces llega alguna grabación válida a los primeros 4 y 20 puestos.
3. **Comparar el título principal.** Separar créditos, alias y rasgos de versión antes de normalizar. Para desempatar, usar similitud de la cadena completa junto a la cobertura de palabras. Dar menos peso a términos muy frecuentes dentro del repertorio del artista. No eliminar automáticamente «en vivo», «pista» o «acústico» cuando se pidieron expresamente.
4. **Separar la confianza del canal.** [ChannelTrust](../../ytdl_core/channels.py#L174) aprende también de descargas sin confirmar. Para evitar reforzar errores, contar aciertos y correcciones por ID de canal y artista. Como primer experimento, usar `(aciertos + 1) / (aciertos + errores + 2)` con solo etiquetas confirmadas. Una ausencia de huella no cuenta como error.
5. **Verificar según riesgo.** En el historial, 386 de 386 entradas descargadas o verificadas alcanzan los 70 puntos que hoy permiten [omitir la huella](../../ytdl_core/core.py#L1644) en modo automático. Solo 70 tienen huella confirmada. Esto no indica qué opciones se usaron ni cuántas son erróneas. Probar la huella si hay poco margen, edición dudosa o créditos contradictorios. Conservar el ID de grabación que [hoy se descarta](../../ytdl_core/fingerprint.py#L243). Si no hay coincidencia y persiste el conflicto, probar otro candidato o revisar.

## Qué preguntaría al modelo

Mantendría la separación de canción e intérprete. Cambiaría el [contrato de preguntas](../../ytdl_core/decision_questions.py#L202) para preguntar por evidencia observable. Enviaría el título original, el principal y el alias por separado, créditos con su procedencia y, si existen, edición e idioma solicitados. El canal no sustituye a un crédito vocal. Si faltan datos, Python puede omitir la pregunta o interpretar una opción explícita de evidencia insuficiente.

| Momento | Pregunta propuesta para el contrato en inglés | Criterio |
|---|---|---|
| Identidad | “Does the main title identify the requested song, allowing spelling and punctuation variants?” | Mostrar títulos sin canal ni popularidad. Si solo coincide un alias, examinar la edición. |
| Intérprete | “Who is explicitly credited as the lead performer of this recording?” | Opciones `requested_artist`, `different_artist`, `conflicting_credits`, `unknown`. No inferir la voz por autor, sello o canal. |
| Idioma | “Does the metadata identify this as a translated performance of the requested song?” | Preguntar ante señales bilingües. Separar traducción del título, interpretación traducida y evidencia insuficiente. Un paréntesis por sí solo no confirma el idioma cantado. |
| Versión | “Which performance type is explicitly indicated by the title or credits?” | Clasificar estudio, directo, pista sin voz, popurrí, otra o desconocida. Comparar con lo solicitado en Python. |
| Finalistas | “Which recording best matches the requested edition, considering the lead performer, language and release?” | Ofrecer A, B, ninguna y evidencia insuficiente. Mostrar las diferencias de edición, no las puntuaciones. Invertir el orden en pruebas para detectar sesgo. |

Estas preguntas son hipótesis. Probaría primero dos preguntas por candidato y activaría las demás según la evidencia. Con cuatro candidatos serían 8 preguntas iniciales, frente a las 29 actuales por ejecución. Si cuatro requieren idioma y versión y hay un desempate, serían 17. Medir también viajes al servidor y tokens. Una segunda ronda puede aumentar latencia.

**Qué retiraría o trasladaría a código**

- `reference` representa el 40 % del [ranking](../../ytdl_core/decision_questions.py#L404) y acepta la falta de información como concordancia. Con 0,90 aporta 0,36 y supera por sí sola el umbral de 0,35 si ya se pasaron los vetos. Comparar solo atributos presentes en ambos lados y redistribuir el peso. Excluir la fecha de subida como sustituto del año de lanzamiento.
- `origin` mezcla editor y tipo de contenido. `form` y `audio` preguntan por silencios, voces o comentarios que el modelo no oye. Reservar silencio para FFmpeg y buscar señales explícitas de pista, karaoke o reacción en texto. Si sigue la duda de idioma, explorar identificación local sobre dos fragmentos **con voz** y permitir abstención. Probarla previamente con canto, coros e introducciones.
- El [desempate actual](../../ytdl_core/jev.py#L390) se registra pero no interviene en la ordenación. Quitar esa llamada lógica o usarla solo entre finalistas compatibles. Evitar enviar un cuestionario vacío si todos fueron rechazados. Validar presupuestos inferiores a siete preguntas.
- La puntuación se guarda como probabilidad y puede valer 1,15 tras la bonificación. Mantenerla como puntuación de ordenación. Aplicar elegibilidad y umbral en precisión completa **antes** de ordenar o redondear. Para mostrar porcentajes, ajustar una [calibración independiente](https://scikit-learn.org/stable/modules/calibration.html) con ejemplos etiquetados y revisar la frecuencia de aciertos por intervalo. Con una sola ejecución la dispersión cero no demuestra estabilidad.

## Validación y rendimiento

Ejecutar desde la raíz en PowerShell. El diagnóstico lee las listas y, si existe, el estado de descargas. Simula las fuentes y respuestas del modelo. No necesita claves, no modifica la biblioteca ni consulta servicios.

```powershell
.venv\Scripts\python.exe -X utf8 -m tools.audit_selection
```

- **Prueba de estrés.** De 1.905 títulos únicos por artista en cinco listas, encontré 77 pares donde las palabras del primero forman un subconjunto estricto de las del segundo. Con igual canal Topic y duración, colocando primero el más largo, hubo 72 empates. El exacto ganó 5/77 y con desempate por `fuzz.ratio` ganó 77/77. Es una prueba deliberadamente adversa con títulos de listas. No mide precisión en YouTube ni demuestra que sean 77 canciones distintas.
- **CPU.** En 200 ordenaciones con caché caliente y 40 candidatos, las medianas observadas estuvieron entre 0,24 y 0,38 ms. Se excluyen extracción, inferencia y audio. Mantendría Python y RapidFuzz. Medir p50 y p95 por etapa, espera de cola y peticiones por canción en lotes fríos y calientes antes de llevar un núcleo a Rust con PyO3. Las cifras de [la auditoría de rendimiento](RENDIMIENTO.md) corresponden a un contrato anterior de seis dimensiones.
- **Trazabilidad.** Las 395 entradas históricas indican proveedor `heuristic`, aunque 391 registran otro método, incluidos respaldos. [La copia de resultados](../../ytdl_core/core.py#L1800) omite el proveedor. [El registro de calibración](../../ytdl_core/core.py#L1847) identifica al elegido por título y corta a doce. Registrar ID y plataforma, proveedor y versión, contrato, señales previas, vetos originales, motivo de respaldo, decisión inicial, descarga final y corrección humana. Distinguir una corrección de una mera descarga.
- **Experimento.** Congelar los mismos candidatos por petición, etiquetar varias respuestas aceptables o ninguna y separar artistas entre desarrollo y evaluación. Comparar heurística actual, desempate, fusión y preguntas nuevas por separado. Medir recuperación a 4 y 20, acierto en primera posición, falsas aceptaciones por cada 100 descargas automáticas, porcentaje de revisión y p95. Incluir traducciones, versiones bilingües legítimas, homónimos, conciertos solicitados y casos donde falta la correcta. Después, comparar regresión logística con un modelo de ranking por grupos de canciones si se reúnen suficientes etiquetas. Elegir según errores a igual cobertura automática.

### Otras diez descargas para escuchar

El diagnóstico señala títulos sin huella confirmada con coincidencia solo en un alias, términos adicionales de versión o similitud de conjuntos de palabras inferior a 64. Este último corte es exploratorio. Los siguientes son motivos para revisar, sin veredicto sobre el audio.

| Artista | Petición | Indicio en el título de origen |
|---|---|---|
| José Luis Reyes | Alza Tu Voz | Alza Tus Ojos |
| José Luis Reyes | Cuán Grande | Algo Grande Viene Pista |
| José Luis Reyes | Solo Dios | El Dios De Lo Imposible |
| José Luis Reyes | Mi Esperanza | JOSE LUIS DESTINE (MI ESPERANZA) |
| Juan Carlos Alvarado | Fuego | PISTA – DIOS EL MAS GRANDE (FUEGO) |
| Juan Carlos Alvarado | El Shaddai | El Shaddai, Mi capitán (Medley) |
| Juan Carlos Alvarado | Mi Todo Eres Tú | Mi mejor adoración es entregarte todo mi corazón… |
| Los Hijos del Rey | Oh Fuego Ven | Con tu fuego |
| Los Hijos del Rey | Vámonos Hermanos | VÁMONOS HNOS AL SERVICIO DE DIOS |
| Marcos Witt | Majestuoso Poderoso | Poderoso feat. Kike Pavón y Factor de Cambio |

**Alcance.** Pasaron las 770 pruebas existentes. Los experimentos viven en la herramienta de auditoría. No se ejecutó inferencia nueva con Kev, Jev o Decider ni se reemplazaron archivos. El primer cambio que desplegaría sería capturar los candidatos por ID y ejecutar la nueva regla de edición en paralelo al selector actual, registrando desacuerdos antes de automatizarla.
