# Fase 7 · Comparación acústica y rendimiento

13 de diciembre de 2026 · [Mediciones](resultados/resultados_fase7.json) · [Pruebas de audio](resultados/resultados_fase7_audio.json) · [Regresiones](../../tests/test_phase7.py)

## Comparar grabaciones

En el panel de terminal, abre **C** sobre una canción, elige las opciones A y B y
pulsa **H**. El panel utiliza el archivo local si ya existe. Para otras opciones
de YouTube solicita fragmentos temporales y los elimina al acabar, también si
falla el análisis. Esta operación requiere conexión para las opciones remotas.
La tecla H no confirma, rechaza ni reemplaza archivos.

Para dos archivos locales basta con Chromaprint (`fpcalc`).

```powershell
ytdl --compare-audio "candidata.mp3" "referencia.flac"
```

La comparación usa hasta los primeros 180 segundos de cada archivo. Las muestras
obtenidas por el descargador tienen por defecto 90 segundos. Un desfase positivo
significa que el mismo pasaje empieza más tarde en el primer archivo.

Para exigir una referencia durante la descarga, añade una entrada a tus reglas.
Usa una grabación que hayas comprobado y una ruta absoluta. Las rutas relativas
se interpretan desde la carpeta donde ejecutaste el programa.

```json
{
  "Marcos Witt::De Gloria En Gloria": {
    "reference_audio": "C:/Musica/Referencias/De Gloria en Gloria.flac"
  }
}
```

```powershell
ytdl --file song.json --selection-rules selection-rules.json --tui
```

La referencia funciona sin instalar HDemucs ni Whisper. Si también configuras
`--audio-models`, se revisa primero la huella y solo se ejecutan los modelos de voz
e idioma si procede. `--skip-fingerprint` omite AcoustID, pero conserva el requisito
de referencia local. Cuando dos ediciones próximas bloquean la elección, se
comparan hasta tres finalistas con la referencia antes de pedir el dictamen del
modelo. Siguen vigentes los vetos de identidad, los ID de grabación obligatorios,
las preferencias manuales y los requisitos explícitos de AcoustID.

### Interpretación

El algoritmo prueba desfases de hasta 45 segundos y exige al menos 200 cuadros
útiles para el alineamiento y dos tercios de la secuencia más corta en común.
Divide el solapamiento en 3 a 12 tramos y descarta los que apenas varían.
Para confirmar exige un error de bits de hasta el 15 % en conjunto y en al menos
tres cuartas partes de los tramos válidos, sin tramos válidos por encima del 24 %.
Estos son umbrales de trabajo. El porcentaje es una distancia entre huellas.

| Resultado | Significado |
|---|---|
| Coincidencia acústica | La parte analizada es compatible con la misma interpretación. |
| Audio diferente | El patrón difiere de forma amplia y sostenida. |
| Coincidencia parcial | Hay pasajes incompatibles o la distancia cae en la zona dudosa. |
| Evidencia insuficiente | Faltan duración, señal variable o tramos útiles. |

Una remasterización puede coincidir con la mezcla previa. La huella tampoco
determina por sí sola quién canta o qué edición apareció primero. Una referencia
errónea puede bloquear la versión buscada. Las diferencias posteriores al
fragmento analizado pueden pasar inadvertidas.

## Rendimiento y precisión histórica

```powershell
ytdl --performance --output ./downloads
ytdl --file song.json --tui --kev --kev-low-memory
```

- El historial conserva los 500 lotes más recientes de la carpeta en
  `.ytdl-performance.sqlite3`. La consulta muestra los últimos 20. Se registran
  tiempos de cola y ejecución, p50 y p95, estados, revisiones, consultas reutilizadas,
  preguntas, límites de concurrencia y máximos de recursos observados.
  `--no-performance-history` desactiva esta escritura para el lote.
- La etapa más lenta se identifica por tiempo de trabajo total. El p95 muestra
  el tiempo que cubre al 95 % de los trabajos medidos en esa etapa.
  Transferencia y conversión están dentro de la descarga. Las etapas en paralelo
  se solapan y sus tiempos no se deben sumar para calcular el tiempo de pared.
- La precisión se calcula al consultar el historial, con el último voto humano
  para la misma decisión y publicación. Si usas reglas propias, indica también
  `--selection-rules` al consultar. Una raya indica que faltan etiquetas.
  Los casos revisados pueden concentrar errores. El resultado describe ese
  subconjunto y no se extrapola al resto. Se guardan identificadores combinados
  mediante SHA-256, sin títulos, archivos de audio, URL ni respuestas del modelo.
- En lotes paralelos, el límite de cada etapa baja ante presión sostenida de CPU,
  RAM o memoria de la GPU y se recupera gradualmente. Respeta los máximos
  configurados y deja acabar las tareas iniciadas. La lectura de VRAM utiliza
  NVML cuando está disponible para modelos locales. `--fixed-workers` conserva
  los límites fijos. Se mantiene el límite independiente de inferencia.
- Las búsquedas iguales pueden compartir una petición en curso. Las consultas
  individuales se conservan cinco minutos en memoria, las respuestas locales
  validadas diez minutos. Se conservan las claves del candidato, el estado de
  la solicitud y el modelo. `--no-cache` desactiva la reutilización en la descarga.
  Las repeticiones para medir estabilidad consultan siempre al modelo.
- `--kev-low-memory` desactiva grafos CUDA y caché de prefijos al iniciar un
  servidor nuevo. Si Kev ya estaba activo conserva su configuración. La opción
  puede aumentar la latencia en equipos con suficiente memoria.

## Resultados medidos

Se repitió el manifiesto de la [fase 6](FASE6.md) con la caché de respuestas
desactivada y los modelos locales. Se agruparon las preguntas idénticas dentro de
cada petición, devolviendo cada respuesta a sus candidatos correspondientes.

| Medida | Decider | Kev con memoria reducida |
|---|---:|---:|
| Controles correctos | 194/194 | 194/194 |
| Preguntas en controles, antes y ahora | 254 → 246 | 254 → 246 |
| Preguntas en las 11 capturas, antes y ahora | 34 → 32 | 34 → 32 |
| Elecciones distintas respecto a fase 6, incluidas las 15 inversiones | 0 | 0 |
| Peticiones físicas con las inversiones | 117 | 117 |
| Preguntas omitidas incluyendo las inversiones | 20 | 20 |

De las 11 capturas históricas, solo una tiene grabaciones aceptables etiquetadas.
Los modelos conservaron la elección `E_ryat31qT8` para Marcos Witt. En otra prueba,
al repetir el mismo conjunto de 32 candidatos para esa canción, Decider pasó de
2131,49 a 3,05 ms y Kev de 1848,17 a 2,53 ms. Cada segundo intento reutilizó
una respuesta local. Estas mediciones incluyen el primer uso y no predicen el
tiempo de una canción nueva.

La primera prueba de Kev se detuvo al observar 15.944 MiB ocupados de 16.311 MiB
en la GPU y una fuerte ralentización. Con el modo de memoria reducida se observó
una lectura de 11.668 MiB y se completó la prueba. Las cifras son instantáneas
del uso global de la tarjeta, no máximos exclusivos del proceso.

### Descargas y audio

En la solicitud de Marcos Witt, YouTube no ofreció el formato a los clientes
fijados. De 44,66 s, 42,98 s se consumieron en la etapa de descarga. Se eliminó
la repetición de errores de formato permanente y se dejó a yt-dlp elegir sus
clientes por defecto. La segunda prueba obtuvo formatos, pero la transferencia
recibió HTTP 403. No se obtuvo audio de Marcos Witt.

Para medir transferencias completas se usaron [SoundHelix Song 1 y Song 2 de
T. Schürger](https://www.soundhelix.com/audio-examples). Se proporcionaron las URL
directas en lugar de buscar por título. Se ejecutaron clasificación, transferencia,
procesamiento y guardado en carpetas de prueba. Tres lotes de dos archivos en
paralelo tardaron 9,38 s, 11,32 s y 8,73 s. La descarga dominó los tres. La
variación de red y carga impide atribuir una aceleración general al algoritmo.

Con esas dos pistas se verificaron siete controles. Se reconoció la recodificación
a menor volumen y tasa de bits, el recorte de 19 segundos y una introducción de
12 segundos. Se distinguió otra canción incluso al compartir los primeros 30
segundos. El silencio y una muestra de 12 segundos quedaron sin confirmar.

También se probó el desempate del descargador con los dos MP3 reales. Se
simularon dos publicaciones con el mismo título, artista y álbum, conservando
sus duraciones distintas. Se usaron las pistas locales como muestras. Se
alternó cuál de ellas era la referencia y se invirtió el orden de llegada.
Las cuatro ejecuciones eligieron el archivo de referencia. Es un ensayo
controlado de dos grabaciones distintas, no de dos interpretaciones de una obra.

Para repetirlo con dos grabaciones distintas de más de dos minutos se usa
FFmpeg y Chromaprint.

```powershell
python -m tools.benchmark_audio "primera.mp3" "segunda.mp3" audio.json
python -m tools.benchmark_recordings decider.json --frozen casos.json --provider decider
python -m tools.benchmark_recordings kev.json --frozen casos.json --provider kev
python -m pytest -q
```

Los controles de audio cubren transformaciones de dos pistas. La validación
con versiones originales, conciertos, covers y remasterizaciones etiquetadas
del repertorio real corresponde a la fase 8.
