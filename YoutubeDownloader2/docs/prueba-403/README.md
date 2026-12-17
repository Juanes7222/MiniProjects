# Descargas de las 49 grabaciones que dieron HTTP 403

El 16 de diciembre de 2026, entre las 19:16 y las 21:49 en Bogotá, se
completaron **147 intentos**. Cada una de las 49 grabaciones produjo un MP3
válido al menos una vez. Solo se reprodujo un HTTP 403, con 8 trabajadores.
Con estos datos no se puede atribuir el fallo del lote original al número
de trabajadores.

## Resultado por número de trabajadores de descarga

| Trabajadores | MP3 completos | HTTP 403 | Corte 10054 | Tiempo agotado | Tiempo de los tres bloques | Completas por hora |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 40 de 49 (81,6 %) | 0 | 8 | 1 | 1 h 35 min 10 s | 25,2 |
| 4 | 38 de 49 (77,6 %) | 0 | 11 | 0 | 33 min 41 s | 67,7 |
| 8 | 39 de 49 (79,6 %) | 1 | 9 | 0 | 24 min 27 s | 95,7 |

De las 49 grabaciones, 26 se completaron en los tres intentos, 16 en dos y
7 en uno. Las 117 copias completas sumaron 727,46 MB. Todas se decodificaron
con FFmpeg y difirieron menos de un segundo de la duración de referencia.
Los archivos se eliminaron al terminar cada medición. La biblioteca y la cola
de reintentos permanecieron intactas.

## Qué varió durante la prueba

La tabla muestra el orden real de ejecución. Cada celda indica trabajadores,
descargas completas y tiempo de pared del bloque.

| Grupo | Primera pasada | Segunda pasada | Tercera pasada |
| --- | --- | --- | --- |
| A · 17 canciones | 2 · 14/17 · 27 min 08 s | 4 · 13/17 · 17 min 23 s | 8 · 14/17 · 10 min 13 s |
| B · 16 canciones | 4 · 9/16 · 15 min 17 s | 8 · 13/16 · 7 min 39 s | 2 · 14/16 · 40 min 14 s |
| C · 16 canciones | 8 · 12/16 · 6 min 35 s | 2 · 12/16 · 27 min 49 s | 4 · 16/16 · 1 min 01 s |

El tiempo varió incluso al mantener el mismo número de trabajadores. Con
4 trabajadores, la mediana por intento pasó de 221,6 s en B a 14,6 s en C.
Cada grupo tenía canciones distintas y las pasadas se realizaron en momentos
diferentes. La conexión y las condiciones del servicio pudieron cambiar.
Los tiempos describen esta sesión y no permiten predecir una velocidad estable.

| Grabación | 2 trabajadores | 4 trabajadores | 8 trabajadores |
| --- | --- | --- | --- |
| Ríndete a Él · Abraham Zelada | Completa | Corte 10054 | HTTP 403 |
| El Gozo del Señor · Abel Zavala | Completa | Completa | Corte 10054 |
| Unánimes · Abel Zavala | Corte 10054 | Completa | Corte 10054 |

El error 10054 indica que la conexión TCP se restableció de forma abrupta.
La prueba no determina en qué punto de la red se originó el corte. Los
28 casos se cotejaron con los mensajes de yt-dlp. El único tiempo de espera
agotado correspondió a «Alabemos al Creador» con 2 trabajadores.

## Método y alcance

- Se cruzaron los 49 fallos HTTP 403 de `retry_queue.json` con las URL y los
  identificadores finales de `.download_state.json`. Se usaron las mismas
  URL de YouTube en las tres pasadas, sin repetir la búsqueda ni la evaluación
  del modelo. El lote original incluía esas etapas en paralelo.
- Se empleó la función `execute_download` del proyecto, con yt-dlp 2026.12.12,
  yt-dlp-ejs 0.9.0 y MP3 a 192 kb/s. Se realizó un intento por combinación,
  sin reintentos automáticos, sin cookies, sin sustituciones de video y con un
  directorio temporal nuevo para cada archivo. El indicador de trabajadores
  se refiere al máximo de tareas simultáneas, incluidas conversión y validación.
- La semilla 403 determina la división en grupos. Cada grupo pasó por las
  tres configuraciones en orden rotativo. FFmpeg decodificó cada MP3 completo
  con tolerancia de tres segundos frente a la duración almacenada. La prueba
  comprueba la transferencia y el archivo, sin certificar la autoría musical.
- El tiempo de cada bloque incluye sus fallos y la validación. Las tasas se
  calculan dividiendo el total de éxitos entre las horas de esos tres bloques.
  Con una sola observación por combinación, un 403 aislado no basta para
  demostrar ni descartar un efecto de la concurrencia.

## Archivos

- [Comparación por canción](canciones.csv) con separador de punto y coma.
- [Mediciones de los 147 intentos y los 9 bloques](intentos.jsonl) con fechas
  en UTC, tiempos en segundos y subtareas de `timings` en milisegundos.
- [Herramienta de medición](../../tools/benchmark_403.py). La lista de entrada
  depende de los fallos que permanezcan en la cola cuando se vuelva a ejecutar.

Desde la raíz del proyecto, el siguiente comando comprueba la lista sin
descargar. Añadir `--run` inicia las transferencias y crea un informe nuevo.

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_403 --workers 2 4 8 --report nueva-prueba.jsonl
```
