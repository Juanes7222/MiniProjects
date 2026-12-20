# Selección automática cuando hay varias grabaciones

El historial del 17 de diciembre registra 1.264 solicitudes distintas al tomar el último intento de cada pareja de artista y canción. Había 810 descargas o archivos ya presentes y 454 fallos. Las entradas repetidas por reintentos se cuentan una sola vez.

| Motivo del último fallo | Canciones | Nuevas propuestas |
|---|---:|---:|
| El modelo no distinguía los finalistas | 88 | 45 |
| La comparación cambiaba al invertir el orden | 40 | 17 |
| Competían distintas ediciones | 70 | 23 |
| El primer resultado no coincidía con el título y ningún candidato guardado pasó los filtros | 193 | 0 |
| Otros problemas de identificación | 59 | 0 |
| Protección DRM | 4 | 0 |
| **Total** | **454** | **85** |

La reproducción de las decisiones históricas generó [85 propuestas con su criterio](propuestas.csv). De ellas, 64 coincidieron con el ID y el álbum de la auditoría. El resto se apoyó en los créditos de una pista de catálogo frente a una republicación, la coincidencia entre fuentes del mismo álbum, la edición o la distinción entre álbum y recopilación. El historial antiguo omitía algunos identificadores. Para reconstruirlos se usaron el índice local y la caché del mismo video. Los resultados pueden variar si cambia la caché.

De las 193 solicitudes sin un título compatible, solo 14 aparecen con el mismo artista y título en `song.verificado.json`. La auditoría previa clasificaba 42 como posibles atribuciones a otro intérprete y 21 como posibles álbumes. El programa conserva el pedido original cuando no puede justificar una sustitución.

## Prueba local con los mismos candidatos

Se seleccionaron ocho casos espaciados a lo largo de cada grupo de empates, en orden de aparición. Los dos modelos recibieron los mismos 24 grupos de candidatos reconstruidos y cuatro controles adicionales. Se ejecutaron en la GPU local, uno a la vez. Para Kev se usó el entorno CUDA local disponible y dependencias de la caché en un directorio temporal. La ejecución final de Kev usó el modo de memoria reducida.

| Modelo | Selecciones antes del desempate | Con el desempate | Adicionales |
|---|---:|---:|---:|
| Decider 4B v2 | 4/24 | 14/24 | 10 |
| Kev 4B v1.0 | 10/24 | 11/24 | 1 |

Cada comparación reutiliza las mismas respuestas de inferencia, con y sin el nuevo desempate. Ninguna elección previa cambió de ID. Decider y Kev eligieron IDs distintos para «Mi Proveedor» y «Detente». En los controles ambos eligieron `E_ryat31qT8` para «De Gloria en Gloria» con varias alternativas y se abstuvieron cuando solo se ofreció una edición japonesa, una pista instrumental o un intérprete ajeno.

La muestra se concentra en fallos. Estas cifras miden cuántas decisiones se resolvieron. Para medir la precisión hacen falta grabaciones etiquetadas de manera independiente. La auditoría local también alimenta el algoritmo y no sirve como validación independiente. No se transfirió audio ni se modificó la biblioteca durante la prueba.

## Reproducción

Desde la raíz del repositorio, el primer comando lee las [respuestas guardadas](respuestas.json.gz) y reproduce la [comparación por canción](comparacion.csv). El segundo usa el historial y las cachés disponibles en el equipo. Ambos se ejecutan sin consultar modelos ni servicios externos.

```powershell
python -m tools.replay_abstentions --paired auditoria_song/desempate/respuestas.json.gz
python -m tools.replay_abstentions downloads --details
```
