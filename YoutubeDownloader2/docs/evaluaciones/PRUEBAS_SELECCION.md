# Evaluación de la selección de grabaciones

12 de diciembre de 2026 · [Auditoría anterior](REVISION_SELECCION.md) · [Casos de regresión](../../tests/selection_cases.json)

**Marcos Witt, «De Gloria En Gloria».** El selector eligió [la publicación de *Tú y Yo*](https://www.youtube.com/watch?v=E_ryat31qT8) con los candidatos en ambos órdenes, sin fijar un ganador. Al ofrecerle únicamente [la descarga reportada](https://www.youtube.com/watch?v=0O2XfbxNIPc), se abstuvo. El título español de ese video solo aparece como alias. Durante la integración también apareció una instrumental con título exacto (`weT0GESfRbk`). La comprobación del álbum ahora detecta ese caso.

La [regla del proyecto](../../selection-rules.json) conserva el rechazo del usuario para esa petición. Las pruebas anteriores funcionan también sin cargarla. En la evaluación consideré aceptables tanto la edición en vivo de *Tú y Yo* como su remasterización (`4iUEq3VOHos`), con preferencia por la primera. La atribución de la voz y la edición deseada siguen sujetas a confirmación auditiva. Comprobé los hashes de los once MP3 contra el historial después de las pruebas. Los once coincidieron.

## Resultados de dos búsquedas

La primera búsqueda reunió 483 candidatos de YouTube y YouTube Music para once peticiones. Repetí la selección invirtiendo cada lista con Decider 2B v11 local en GPU. Solo tres peticiones pasaron los filtros previos al modelo. La segunda búsqueda, con 482 candidatos, se probó desde la CLI en modo heurístico `--dry-run`, tras ajustar la penalización de remasterizaciones, los créditos inciertos y el desempate. Las listas difieren, así que la tabla no permite atribuir las diferencias al modelo.

| Artista | Canción | Integración con Decider 2B | Prueba final de la CLI |
|---|---|---|---|
| Marcos Witt | De Gloria En Gloria | [E_ryat31qT8](https://www.youtube.com/watch?v=E_ryat31qT8) | E_ryat31qT8 |
| Marcos Witt | Majestuoso Poderoso | [JNsrGoMZLq4](https://www.youtube.com/watch?v=JNsrGoMZLq4) | JNsrGoMZLq4 |
| Los Hijos del Rey | Oh Fuego Ven | [_l31mefbaYs](https://www.youtube.com/watch?v=_l31mefbaYs) | _l31mefbaYs |
| Los Hijos del Rey | Vámonos Hermanos | Revisar | [6CxQk_jCF60](https://www.youtube.com/watch?v=6CxQk_jCF60) |
| José Luis Reyes | Alza Tu Voz | Revisar | Revisar |
| José Luis Reyes | Cuán Grande | Revisar | Revisar |
| José Luis Reyes | Solo Dios | Revisar | Revisar |
| José Luis Reyes | Mi Esperanza | Revisar | Revisar |
| Juan Carlos Alvarado | El Shaddai | Revisar | Revisar |
| Juan Carlos Alvarado | Fuego | Revisar | Revisar |
| Juan Carlos Alvarado | Mi Todo Eres Tú | Revisar | Revisar |

«Revisar» indica que el selector se abstuvo. La simulación no crea una descarga ni una tarea de revisión. Antes de los cambios se podían elegir «Alza Tus Ojos» para «Alza Tu Voz» y un popurrí para «El Shaddai». En pruebas aisladas, ninguno de los once registros históricos pasó automáticamente. El campo `previous_filter_reason` indica el primer motivo de descarte encontrado en los metadatos históricos. Solo el caso de Marcos Witt tiene una corrección del usuario y grabaciones de referencia para la evaluación. Los otros diez proceden de indicios en los metadatos. Los enlaces son candidatos pendientes de escuchar. No se puede estimar la precisión general con una sola petición etiquetada.

## Qué cambió y qué se midió

- **Búsqueda.** El coordinador reparte las consultas sin bloquear un hilo a la espera del mismo grupo. Se conservan las posiciones y se fusionan resultados por plataforma e ID con Reciprocal Rank Fusion. En tres listas disjuntas de diez resultados, un límite de veinte pasó de 10/10/0 a 7/7/6. Se probaron valores de k de 10, 30 y 60 con listas simuladas. El valor 30 es provisional.
- **Selección.** Se comparan el título principal, las palabras distintivas, los créditos, el álbum y la versión. Los vetos se respetan también al buscar reemplazo. Con 77 pares adversos extraídos de 1.905 títulos, el título exacto ganó 77 veces frente a 5 antes. El ensayo coloca el título largo primero e iguala canal y duración.
- **Coste de ser conservador.** Con los metadatos históricos, 67 de 70 descargas confirmadas por huella siguieron pasando el filtro. Tres requieren revisión adicional, «Salmo 61» de Alejandro Alonso, «Mi Cristo Vive» de Danny Berríos y «Verdadero Adorador» de Jorge Lozano en versión pista. Esto mide retención sobre metadatos históricos, sin volver a identificar el audio.
- **Modelo.** El contrato v4 pregunta por título e intérprete, añade idioma y versión según las señales y compara finalistas cercanos con posibilidad de abstención. Cuatro candidatos requieren entre 8 y 17 preguntas en una ejecución, frente a 29 anteriormente. Las políticas de veto se probaron con respuestas simuladas de Kev, Jev y Decider. La inferencia real se hizo con Decider 2B, sin repetir la corrida en GPU tras los últimos ajustes.
- **Audio.** La detección opcional con Whisper Base y dos fragmentos con voz coincidió en español para «El Shaddai» y «Oh Fuego Ven». Se abstuvo en las otras nueve. En «De Gloria En Gloria» solo un fragmento indicó portugués (0,942). Esta prueba no identifica al cantante.
- **Rendimiento.** La simulación de once peticiones tardó 51,02 s con caché vacía y 1,25 s al repetirla. Son dos ejecuciones del código nuevo. En 200 ordenaciones locales de 40 candidatos la mediana fue 1,01 ms y el p95 fue 1,86 ms. El análisis adicional cuesta más CPU que el anterior (medianas de 0,24 a 0,38 ms). Mantuve Python y RapidFuzz por el bajo coste absoluto frente a la búsqueda.
- **Validación.** Pasaron 809 pruebas, incluidas las 39 de selección de grabaciones. Las pruebas de regresión no necesitan las grabaciones de la biblioteca. Ruff y mypy finalizaron sin errores.

## Repetir las pruebas

Desde la raíz en PowerShell, las dos primeras órdenes funcionan sin consultar YouTube. La tercera solicita metadatos y conserva la lista obtenida. La cuarta usa esa captura sin repetir la búsqueda. Los resultados en vivo pueden cambiar.

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest -q
.venv\Scripts\python.exe -X utf8 -m tools.audit_selection
.venv\Scripts\python.exe -X utf8 -m tools.replay_selection --capture candidatos.json
.venv\Scripts\python.exe -X utf8 -m tools.replay_selection --input candidatos.json --reverse
```

Para repetir con un servidor Decider activo, añade `--decider-url http://127.0.0.1:8010` a la última orden. La herramienta de evaluación usa reglas solo si se indica `--selection-rules selection-rules.json`. La CLI de descarga sí lee ese archivo por defecto desde el directorio de trabajo. Para comparar la fusión, cambia `--rrf-k` al obtener una captura nueva. El registro opcional `--decision-calibration-log decisiones.jsonl` de la CLI permite revisar las selecciones por ID.

## Entrenamiento opcional

El entrenamiento de regresión logística y su calibración se comprobaron con datos sintéticos. No se activaron pesos entrenados con el historial. Una descarga por sí sola carece de valor como etiqueta de acierto.

1. Copia una captura a `etiquetas.json`. En cada petición revisada, añade `expected` con todos los IDs aceptables. Usa `[]` si ninguno sirve y omite el campo si no lo sabes.
2. Asigna `split` con valor `train`, `calibrate` o `test`. Cada artista debe aparecer en una sola partición. Las tres necesitan ejemplos positivos y negativos que sobrevivan a los filtros.
3. Instala la dependencia opcional, entrena y comprueba el error de Brier y la curva de calibración antes de usar los pesos.

```powershell
.venv\Scripts\python.exe -m pip install ".[training]"
.venv\Scripts\python.exe -m tools.train_selection etiquetas.json ranker.json
.venv\Scripts\ytdl.exe --selection-ranker ranker.json --file song.json --dry-run
```

Queda pendiente reunir etiquetas independientes para comparar el modelo entrenado con el heurístico a igual porcentaje de selección automática. Al evaluar, revisa cuántas peticiones están etiquetadas junto a la recuperación a 4 y 20, el acierto en primera posición, la tasa de falsas aceptaciones y la proporción que requiere revisión.
