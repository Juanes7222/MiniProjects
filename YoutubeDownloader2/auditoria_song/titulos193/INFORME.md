# Revisión de 193 solicitudes con problemas de título

La terminal puede usar directamente [song.json](../../song.json). De las 1.553 solicitudes originales, **1.341** tienen una entrada en la lista, **12** se agruparon con otra pista y **200** permanecen en [pendientes.csv](pendientes.csv). Los números de fila se refieren a [auditoria.csv](../auditoria.csv), que conserva los nombres originales.

## Qué cambió

Se revisaron los 193 fallos cuyo último intento figuraba como `no_match` con `weak_title` en el primer candidato. El [detalle por canción](revision.csv) incluye la consulta original, los nombres utilizados, el motivo de la decisión, referencias y resultados de búsqueda. Los CSV usan punto y coma como separador.

| Estado en la revisión | Filas | Tratamiento |
|---|---:|---|
| Nueva | 16 | Se incorporaron a las 1.325 de la fase 8. |
| Ajustada | 8 | Se precisó el crédito, la edición o el título de una pista de la fase 8. |
| Corregida | 16 | Se trasladó la corrección anterior al archivo principal. |
| Confirmada | 8 | Se conservó el nombre original con respaldo de catálogo. |
| Agrupada | 3 | Las filas 315, 670 y 1140 corresponden a las pistas 314, 197 y 1157. |
| Pendiente | 142 | No se identificó una grabación con suficiente respaldo. |

Las otras 58 pendientes del archivo original estaban fuera de estas 193. Se conservaron por separado en el mismo CSV de pendientes. El campo de origen permite distinguirlas. Los enlaces de una fila pendiente pueden corresponder a propuestas descartadas o a álbumes.

## Evidencia y límites

Se consultaron YouTube Music y Deezer para los 193 pares originales y se cruzaron los resultados con catálogos de Apple Music por artista. Para las 160 solicitudes que seguían abiertas se hicieron búsquedas web adicionales. Una mención en una lista de reproducción o una coincidencia de título con otro artista no bastó para decidir.

Las publicaciones respaldan las canciones y créditos seleccionados. En **11 de las 16 altas**, identificar la intención de la solicitud exigió interpretar el título o el artista. Se marcan como «Título interpretado» o «Atribución interpretada» en la columna Criterio. En particular, [Como Dijiste](https://music.apple.com/us/song/1321569045) se atribuyó a Christine D'Clario. No se confirmó una versión de Marcela Gándara. Los popurrís se incluyen como pistas completas.

- [Jesús Contigo Va](https://music.apple.com/us/album/jes%C3%BAs-contigo-va-single/1589832324) se busca con el crédito conjunto que figura en [la publicación de Jan Michael](https://www.youtube.com/watch?v=WgjzgYYuBd4).
- [Libre](https://music.amazon.es/tracks/B077989BB7) es una pista de *Libertad*, de René González. En cambio, el título de álbum *Mi Viaje* no permitió elegir una pista de Danilo Montero.
- Se buscó a Melissa Quiles como Melissa solo en tres pistas de *Anhelo oír... la voz* cuyos identificadores coincidieron con los de la auditoría. [Apple Music](https://music.apple.com/us/song/1327126648) recoge ambos nombres.
- Se mantuvo la referencia [en español de De Gloria en Gloria](https://www.youtube.com/watch?v=E_ryat31qT8). «Alza Tu Voz» quedó pendiente para evitar sustituirla por «Alza Tus Ojos».

## Prueba de búsqueda

Se usaron `search_ytmusic_official` con límite de cinco resultados y `rank_results` con configuración predeterminada sobre las 48 filas individuales de este grupo que entraron en la lista. Se consideró apto el primer resultado con puntuación positiva y sin motivo de revisión. Con las solicitudes originales ninguno cumplió ese criterio. Tras cambiar 40 consultas, **40 de 48** tuvieron un primer resultado apto. En las ocho consultas sin cambios se reutilizó el resultado inicial. Las tres filas agrupadas y las 142 pendientes quedan fuera de esa comparación.

Las ocho filas con publicación documentada pero sin un primer resultado apto fueron 323, 324, 336 y 337 de Los Hijos del Rey, 690 de Vicente Montaño y 1006, 1008 y 1013 de Melissa Quiles. Siguen en la lista para las demás fuentes del descargador.

Las consultas se ajustaron con esos mismos resultados. Esta prueba mide la recuperación de candidatos en ese grupo concreto. No mide la precisión general de los modelos ni comprueba el audio o la descarga. Los resultados del catálogo pueden cambiar. El archivo pasó por el lector de la terminal y se comprobó la unicidad de las 1.341 claves normalizadas de artista y canción.
