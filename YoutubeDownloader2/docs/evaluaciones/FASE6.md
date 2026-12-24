# Fase 6 · Búsqueda, selección y revisión de grabaciones

13 de diciembre de 2026 · [Guía de terminal](../TERMINAL.md) · [Pruebas de regresión](../../tests/test_phase6.py)

## Qué puedes comprobar en la terminal

En **Decisión** puedes ver cuántos candidatos se consideraron, las principales
señales a favor, el rival más cercano según la puntuación y los motivos de
descarte más frecuentes. En la simulación, el **ID propuesto** puede requerir
verificación. Abre la comparación con `C` para inspeccionar los créditos, la
edición y las respuestas disponibles del modelo.

El historial guarda el motivo de la segunda búsqueda, las consultas adicionales,
la cantidad de candidatos nuevos y un resumen de la decisión. Las descargas antiguas
solo muestran la evidencia que se conservó cuando se ejecutaron.

## Qué cambia en el motor

- Si la primera búsqueda deja dudas, se prueban hasta dos consultas adicionales
  de YouTube según el problema observado. Se da prioridad a la referencia de álbum,
  la coincidencia como título alternativo, el crédito ambiguo o la versión incorrecta.
  Se evitan consultas repetidas y se combinan las apariciones del mismo video mediante RRF.
- Dos créditos estructurados incompatibles para el mismo ID requieren revisión.
  Las reglas del usuario permiten fijar una grabación concreta y conservar rechazos.
- Una edición ajena al álbum de referencia requiere evidencia de que comparte la
  grabación. Si se conoce el identificador de referencia y falta el del candidato,
  se exige confirmar la huella. Una regla explícita de álbum sigue siendo vinculante.
- Se distinguen remasterizaciones, versiones en directo y acústicas, regrabaciones,
  pistas, mezclas, fragmentos, popurrís y covers. Un concierto puede ser la edición
  original. Para comparar con una remasterización se usan también los créditos,
  el título, la duración y el álbum. Los metadatos por sí solos no prueban cuál fue
  la primera publicación histórica.
- La revisión activa considera desacuerdos, huellas contradictorias y duplicados.
  Para solicitudes pendientes del mismo artista y canal, estima cuánto reduciría
  una respuesta humana la incertidumbre sobre el canal con una distribución
  beta inicial de parámetros 1 y 1. Esta estimación solo ordena la cola.
  Las alertas automáticas no se convierten en etiquetas de entrenamiento.

## Auditoría local

```powershell
ytdl --audit-library --output ./downloads
ytdl --file song.json --output ./downloads --tui --review --active-review
```

La primera orden lee `.download_state.json` y las reglas configuradas. Escribe
o actualiza `selection_audit.json` dentro de esa carpeta. Comprueba las rutas,
los títulos, las decisiones y los identificadores guardados. Busca solicitudes
distintas que compartan un ID de publicación o un MD5 registrado. No vuelve a
calcular huellas, no escucha el audio y no modifica los archivos de la biblioteca.
Un duplicado es una pista para revisar, no una instrucción de borrado.

La cola de la terminal recalcula los hallazgos y muestra los asociados a la lista
abierta. Puede aparecer una canción con huella confirmada si existe una contradicción
independiente. Una aprobación humana se respeta mientras corresponda al mismo
medio. Para probar este flujo se usaron archivos temporales.

## Resultados con los modelos locales

[Comparación completa](resultados/resultados_fase6.json) · [Búsquedas nuevas](resultados/resultados_fase6_busqueda.json)

Se reutilizó el mismo manifiesto congelado de 205 solicitudes de la fase 3.
Los 194 controles incluyen 87 solicitudes con el álbum esperado, 87 con otra
edición presentada en solitario y 20 casos de identidad, idioma y versión.
Se contó como acierto tanto elegir una opción admitida como abstenerse cuando
no había ninguna válida.

| Motor | Aciertos anteriores | Aciertos actuales | Aceptaciones del álbum incorrecto, antes y ahora | Preguntas en los controles, antes y ahora |
|---|---:|---:|---:|---:|
| Heurística | 98/194 | 185/194 | 87 → 0 | 0 → 0 |
| Decider local | 110/194 | 194/194 | 84 → 0 | 437 → 254 |
| Kev local | 107/194 | 194/194 | 87 → 0 | 437 → 254 |

Los tres motores conservaron los 87 positivos de álbum. El filtro previo explica
el aumento de aciertos. Cada modelo recibió 183 preguntas menos en los controles
(41,9 %). Se invirtió el orden en los 15 casos con varios candidatos y ninguna
selección cambió. La referencia anterior de los modelos procede de las ejecuciones
guardadas de la fase 3. La referencia heurística se midió antes de este cambio.

Las otras 11 solicitudes son capturas históricas. Solo «De Gloria en Gloria»
tiene opciones aceptables etiquetadas. Ambos modelos eligieron la misma publicación
para esa canción y propusieron «Majestuoso Poderoso», que aún requiere validación
humana. Se abstuvieron en las nueve restantes. Por tanto, los resultados de
los controles no estiman la precisión sobre la biblioteca completa.

### Segunda comprobación con búsquedas nuevas

Se recuperaron metadatos públicos y se congeló el mismo conjunto para ambos modelos.
Se repitió cada evaluación en orden inverso sin cambios de decisión.

| Solicitud | Candidatos | Elegibles | Resultado |
|---|---:|---:|---|
| Marcos Witt · De Gloria en Gloria | 32 | 5 | Ambos eligieron [E_ryat31qT8](https://www.youtube.com/watch?v=E_ryat31qT8) con 16 preguntas cada uno. La versión portuguesa coincidía solo por su título alternativo. |
| José Luis Reyes · Cuán Grande | 44 | 0 | La segunda ronda aportó 11 candidatos. Ninguno pasó el filtro de identidad. No se enviaron preguntas al modelo. |

La cantidad de resultados de red puede variar. El segundo caso queda abierto y
la ausencia de una coincidencia no demuestra que la canción no exista.
En estas comprobaciones se usaron únicamente Decider y Kev en la GPU local.
Se evaluaron metadatos sin descargar audio ni cambiar las listas.

## Cómo repetir la evaluación

Con los catálogos, las capturas y el índice local de la [fase 3](APRENDIZAJE_FASE3.md)
se puede preparar un manifiesto. Para comparaciones exactas conserva el mismo
archivo de entrada y sus resultados anteriores. La herramienta verifica el SHA-256
del manifiesto y la correspondencia entre solicitudes, etiquetas y tamaños de grupo.

```powershell
python -m pytest -q
python -m tools.phase3_manifest .pytest_cache/live.json .pytest_cache/library artist-index.local.json casos.json
python -m tools.benchmark_recordings heuristica.json --frozen casos.json --provider heuristic
python -m tools.benchmark_recordings decider.json --frozen casos.json --provider decider
python -m tools.benchmark_recordings kev.json --frozen casos.json --provider kev
python -m tools.compare_selection comparacion.json heuristica.json decider.json kev.json
```

Para las dos últimas evaluaciones se necesitan los servidores locales de los
modelos. Se puede pasar `--port` si el servidor usa otro puerto. Los JSON resumidos
incluyen el identificador del manifiesto y omiten las respuestas completas de los
proveedores. Los archivos completos de esta ejecución son locales y están en
`.pytest_cache`, que puede limpiarse entre ejecuciones.
