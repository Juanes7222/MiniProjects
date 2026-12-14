# Fase 10 · Comparación de finalistas y huellas acústicas

14 de diciembre de 2026 · [59 canciones nuevas](comparacion.csv) · [325 casos históricos](historicas.csv) · [Métricas y cambios por fila](metricas.json)

**Decider recupera más identificadores exactos y también selecciona más publicaciones alternativas.** Kev mantiene una mayor proporción de coincidencias entre las decisiones automáticas en el conjunto histórico. En la muestra nueva la heurística obtuvo el mayor número de coincidencias. La diferencia es pequeña. Se mantienen los proveedores configurados por el usuario.

## Canciones nuevas

Se fijaron [59 solicitudes de 30 artistas](nuevas.json) antes de cambiar la decisión. Se excluyeron títulos de la lista original y títulos e identificadores de los candidatos históricos revisados. Se eligieron hasta dos pistas por artista, con título único dentro del repertorio e ID único en el índice, de álbumes que ya tenían otras canciones en el conjunto de referencias. Los títulos son nuevos para la evaluación y los intérpretes son conocidos. Se ordenó por SHA-256 de `F10:` seguido del ID, sin observar primero la respuesta de los modelos.

Se capturaron [2.097 candidatos](nuevas.json.gz) sin cargar el índice de respuestas, sin fijar álbumes ni proporcionar los IDs esperados a los modelos. Las 59 referencias aparecieron en las búsquedas y 55 quedaron entre las primeras cuatro. Son referencias de catálogo, sin certificación humana de la edición original.

| Selector | ID exacto | Otro ID | Revisión | Exactos entre elegidas |
|---|---:|---:|---:|---:|
| Heurística · ambas fases | 54 | 5 | 0 | 91,5 % |
| Decider · fase 9 | 51 | 4 | 4 | 92,7 % |
| Decider · fase 10 | 53 | 5 | 1 | 91,4 % |
| Kev · fase 9 | 52 | 4 | 3 | 92,9 % |
| Kev · fase 10 | 51 | 4 | 4 | 92,7 % |

Decider recuperó «Un Corazón Limpio» de Marco Barrientos y «En La Azotea» de Jesús Adrián Romero. Pasó de revisar «Cierro Mis Ojos» a elegir otro ID. Kev envió «Un Corazón Limpio» a revisión al no obtener dos votos compatibles. Se mantuvieron las etiquetas originales. No se utilizó esta muestra para entrenar clasificadores.

## Referencias históricas

Se usaron los mismos 95 casos con referencia y 230 solicitudes sin una etiqueta inicial, incorporando las 26 ampliaciones de catálogo de la fase 9. La comparación principal usa solo las 95 referencias. Las reglas de desempate se desarrollaron con estos ejemplos.

| Selector | ID exacto | Otro ID | Revisión | Exactos entre elegidas |
|---|---:|---:|---:|---:|
| Heurística · ambas fases | 52 | 33 | 10 | 61,2 % |
| Decider · fase 9 | 50 | 11 | 34 | 82,0 % |
| Decider · fase 10 | 60 | 23 | 12 | 72,3 % |
| Kev · fase 9 | 51 | 11 | 33 | 82,3 % |
| Kev · fase 10 | 52 | 10 | 33 | 83,9 % |

Decider ganó 12 referencias y perdió dos, «Alguien» y «Amanece». Kev ganó tres y perdió dos, «El Viejo y el Enano» y «Dios Proveerá». El aumento de selecciones con otro ID impide concluir que todas las abstenciones evitadas fueran innecesarias. Una publicación diferente puede contener la misma grabación, otra mezcla o una versión distinta. Las pruebas de metadatos no certifican esa equivalencia.

Entre las 230 solicitudes originales sin ID esperado, Decider propuso 12 videos y Kev 15. Se mantienen como propuestas sin asignarles una tasa de acierto. No se cambió la lista verificada, el historial de correcciones ni la biblioteca.

## Qué cambió

- La versión 7 de las preguntas distingue al vocalista principal de los invitados, los autores y el canal distribuidor. Pregunta por cambios de interpretación, remezclas y remasterizaciones. Un conflicto entre lanzamientos por sí solo ya no dispara una pregunta sobre el idioma.
- La comparación A/B en ambos órdenes ya existía. Ahora presenta las etiquetas de edición y las notas relevantes de los créditos de cada opción. Mantiene las opciones de que ninguna sirva o falte evidencia. Se conservan los límites de preguntas y los vetos individuales.
- Se permite resolver una duda de publicación cuando ambos finalistas están aprobados de forma independiente y coinciden exactamente el título principal, los créditos e IDs de intérpretes, los invitados, el álbum, la duración y las etiquetas de edición. Se descartan contradicciones de año, idioma e identificadores de álbum o grabación. Si las dos respuestas son inciertas, o si el único voto direccional favorece la ficha de álbum y el otro es incierto, se prioriza la publicación documentada del álbum. Votos opuestos o un voto por «ninguna» impiden esta excepción. Se usó en ocho casos con Decider y seis con Kev. La traza la distingue de una coincidencia acústica.
- Los controles de atribución y versión dieron **14 de 14** con cada modelo. Ambas alternativas eligieron `E_ryat31qT8` para «De Gloria en Gloria» en la búsqueda histórica y en los dos órdenes del control con la versión portuguesa, la remasterizada y la instrumental. Invertir la entrada no cambió la selección en ninguna de las dos muestras.

## Comparación acústica opcional

En descargas con modelo se puede activar con `--compare-finalists`. Se deja desactivada de forma predeterminada porque puede solicitar hasta dos fragmentos temporales de YouTube por canción. Requiere FFmpeg y Chromaprint (`fpcalc`). Los servidores locales deben estar configurados como en la ejecución normal.

```powershell
ytdl --file auditoria_song/song.verificado.json --decider --compare-finalists
ytdl --file auditoria_song/song.verificado.json --kev --compare-finalists
```

La comparación se limita a candidatos cercanos y compatibles o a un conflicto aislado entre dos publicaciones. Se rechazan contradicciones de versión, grabación, idioma e intérprete. Las reglas de referencia de audio del usuario mantienen prioridad. Solo se acepta evidencia positiva fuerte con al menos 55 segundos superpuestos, cobertura del 80 %, como mínimo cuatro ventanas, un 90 % de ventanas coincidentes y buenos extremos. Una introducción compartida es insuficiente. Si faltan fragmentos se conserva la decisión por metadatos y se registra la indisponibilidad. Un desacuerdo acústico o una coincidencia insuficiente no resuelven el empate. Los archivos temporales se eliminan también ante errores y los modelos reciben solo texto.

[Dos intentos con YouTube](intentos_youtube.json) terminaron con HTTP 403. No se verificó el audio de esos videos. Las tablas de selección se calcularon con metadatos, sin atribuir las mejoras al audio. Se hicieron dos comprobaciones separadas.

1. [Siete pruebas acústicas locales](controles_audio.json) con archivos de SoundHelix y variantes generadas mediante FFmpeg. La recodificación, un corte de 19 segundos y una introducción de 12 segundos coincidieron. Una pieza diferente y dos fragmentos que solo compartían el inicio se distinguieron. El silencio y un clip corto quedaron sin evidencia suficiente. Se reprodujeron las siete mediciones ante un empate con metadatos ficticios en [Decider](audio_decider.json) y [Kev](audio_kev.json). Ambos aceptaron las tres coincidencias y se abstuvieron en los otros cuatro casos.
2. [Muestras públicas de Apple Music](avances_publicos.json) de tres pares reales. La edición en vivo de «De Gloria en Gloria» y su remasterización coincidieron durante 27,36 segundos. En «La Plática» los segmentos comparados fueron diferentes, lo que también puede deberse a que los avances cubren pasajes distintos. En «Una Nueva Melodía» frente a su pista de acompañamiento la evidencia fue incierta. Ningún avance cubrió los 55 segundos exigidos para decidir.

## Reproducción

Se usaron Decider 4B v2 y Kev 4B v1.0 locales en CUDA con los pesos en caché. Se mantuvieron desactivados `KEV_FUSED`, `KEV_CUDA_GRAPHS` y `KEV_PREFIX_CACHE` por compatibilidad. Para las canciones nuevas se ejecutó la fase 9 desde una copia previa del código de `bbac927`. Para las históricas se usaron las respuestas de fase 9 archivadas. Los candidatos, el orden de preselección y la huella SHA-256 se validan en cada repetición. El presupuesto fue de cuatro candidatos y se desactivó la reutilización de inferencias entre pasadas.

Se ajustó la regla de voto incierto después de observar los empates históricos. Se repitieron con Kev las 20 solicitudes en que hubo una preferencia y una respuesta incierta en alguna pasada, incluidas dos de la muestra nueva. En estas dos la regla de catálogo no era aplicable. Decider usó el ajuste en todo el histórico y no presentó ese patrón en la muestra nueva. Las respuestas iniciales y la repetición están en [resultados.json.gz](resultados.json.gz).

Para reconstruir las métricas y los CSV sin conexión desde la raíz del proyecto se usa el primer comando. El segundo exporta los manifiestos adicionales para una repetición con modelos locales.

```powershell
.venv/Scripts/python.exe -m tools.phase10_results auditoria_song/fase10
.venv/Scripts/python.exe -m tools.phase10_results auditoria_song/fase10 --prepare .pytest_cache/repeticion10
```

Para cada proveedor local, se puede usar `tools.benchmark_recordings` con `--frozen`, los manifiestos exportados `hist10.json` y `controls10.json`, la captura `nuevas.json.gz` y el control `../fase8/control.json`. Los nombres de los archivos de salida se construyen con los prefijos `hist10`, `qc10`, `new10` y `witt10`, seguidos de un guion, el proveedor y `.json`. Para las dos muestras se incluye también `heuristic`. La medición anterior de las canciones nuevas usa `base10`. Una importación con `--runs` actualiza el archivo de resultados y las tablas. Las pruebas de audio se pueden repetir con `tools.phase10_audio auditoria_song/fase10 decider` o `kev`.
