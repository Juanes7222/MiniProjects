# Fase 4 · Clasificación por solicitud, audio y revisión activa

13 de diciembre de 2026 · [Resultados y métricas](resultados/resultados_fase4.json) · [Modelo entrenado](modelos/ranker.lambdamart.experimental.json) · [Pruebas](../../tests/test_phase4.py)

Las tres funciones se activan por separado. La búsqueda habitual conserva sus reglas y sus vetos. Las pruebas de esta fase usaron el catálogo guardado, inferencia local de audio y muestras generadas para el ensayo. La biblioteca y las listas permanecieron intactas.

## LambdaMART

LightGBM aprendió a ordenar alternativas de la **misma solicitud** con 50 árboles. Se entrenó con 765 grupos que tenían al menos una edición válida y una incorrecta. Se calibraron las puntuaciones con 92 grupos de otros artistas. La prueba de calibración contó con 943 grupos competitivos y 2.135 candidatas. Su Brier fue 0,14027. La calibración corresponde a la identificación de ediciones en este catálogo. No mide la probabilidad de aceptación humana.

La prueba de primer puesto usó las mismas 951 solicitudes recuperables de la fase 3, incluidas ocho con una sola alternativa elegible. El modelo añade un máximo de 40 puntos a las candidatas que pasan los filtros. La exportación en JSON se comparó con los resultados de LightGBM durante el entrenamiento y se carga sin instalar LightGBM en el descargador.

| Duración de referencia | Heurística | LambdaMART | Diferencia |
|---|---:|---:|---:|
| Exacta, del propio catálogo | 676 | 738 | +62 |
| Desviación simulada de hasta 3 s | 703 | 739 | +36 |
| Desviación simulada de hasta 10 s | 627 | 619 | −8 |
| Sin duración | 447 | 447 | 0 |

Con hasta tres segundos de desviación, el acierto subió de 73,92 % a 77,71 % y NDCG@4 pasó de 0,9022 a 0,9164. Los clasificadores de árboles de la fase 3 obtuvieron 749 aciertos en esa comparación. LambdaMART queda como **opción experimental**. Estos ensayos comparten el conjunto de evaluación y son sensibles a la calidad de la duración.

En las 11 capturas históricas, el clasificador experimental con la heurística mantuvo las mismas elecciones al invertir los candidatos. Seleccionó [«De Gloria en Gloria» de Marcos Witt](https://www.youtube.com/watch?v=E_ryat31qT8), «Majestuoso Poderoso» y «Oh Fuego Ven». Las dos últimas no tenían un ID de referencia. La última provenía de un canal sin créditos suficientes y quedó en revisión con los modelos de decisión en la fase anterior. En esta fase se aisló el comportamiento del clasificador sin consultar Decider, Kev ni Jev.

Para probar la clasificación sin descargar canciones, desde la raíz del proyecto en PowerShell se puede ejecutar lo siguiente.

```powershell
.venv\Scripts\ytdl.exe --file song.json --dry-run --selection-ranker docs/evaluaciones/modelos/ranker.lambdamart.experimental.json
```

## Verificación acústica local

Preparé HDemucs y Whisper Small en una carpeta local separada. La instalación de PyTorch del entorno principal falló al cargar una DLL. El intérprete aislado de Python 3.12 funcionó con la GPU. Los pesos y el entorno están en la caché del usuario y quedan fuera del repositorio. El análisis externo inicia un proceso por muestra y puede aumentar considerablemente la latencia en lotes grandes.

Para activar la comprobación **durante una descarga**, estas opciones exigen voz en español salvo que se pida una pista instrumental o una regla de la canción indique otro idioma. El ejemplo omite la consulta externa a AcoustID. La búsqueda y descarga de canciones sí requieren conexión.

```powershell
$models = "$HOME\.cache\ytdl\audio-models"
.venv\Scripts\ytdl.exe --file song.json --audio-models $models --audio-python "$models\venv\Scripts\python.exe" --audio-language es --skip-fingerprint
```

- El análisis reutiliza el fragmento de verificación cuando está disponible y usa hasta 90 segundos de audio. HDemucs separa la voz. Se mide su energía relativa en bloques de seis segundos. Se requieren cuatro bloques válidos y dos con voz a −16 dB o más para señalar presencia de voz. Se marca probable instrumental si hay al menos seis válidos y todos quedan a −27 dB o menos. Son umbrales provisionales.
- Whisper vota sobre audio vocal de dos mitades distintas. Se requiere coincidencia y confianza de al menos 0,75 en ambas para confirmar un idioma. Si se exige idioma y falta evidencia se descarta la candidata. El modelo no genera ni guarda una transcripción.
- Una regla opcional `reference_audio` en `selection-rules.json` indica la ruta de un archivo local de confianza. Chromaprint compara los primeros 90 segundos admitiendo desplazamientos de hasta 40 tramas en ambos sentidos. Exige al menos 200 tramas comparables y suficiente variación. Una distancia de bits mayor de 0,15 o una comparación inconclusa impide la descarga automática. El inicio de ambas grabaciones debe ser parecido.
- Si se activa AcoustID, sus vetos siguen aplicándose. Una huella positiva tampoco anula un conflicto de idioma o voz. Cada suplente se comprueba con su propio audio. Si ninguna opción es válida, se solicita revisión. El estado guarda las mediciones en `audio_evidence`.

**Prueba local.** Pasaron ocho comprobaciones sobre voz sintetizada en español e inglés mezclada con tonos musicales, una pista sin voz, una mezcla de idiomas y una recodificación MP3. La distancia de la copia MP3 frente al original fue 0,00047. Frente a la muestra en inglés fue 0,41145. La mezcla de idiomas no produjo un idioma confirmado. La instrumental resultó demasiado repetitiva para confirmar una huella y se identificó por separación de voz. No se encontró el MP3 histórico de Marcos Witt en las carpetas disponibles. Queda por medir el rendimiento con canto real, coros e introducciones largas. Identificar voz e idioma por sí solo no acredita al cantante.

## Revisión activa

La cola muestra primero archivos que se pueden escuchar, prioriza conflictos de huella o audio, finalistas cercanos, desacuerdos entre clasificadores y casos inciertos. Considera cuántas correcciones se tienen por artista y evita concentrar todas las primeras revisiones en uno solo. Las decisiones anteriores continúan accesibles. El orden no crea etiquetas ni modifica las canciones.

```powershell
.venv\Scripts\ytdl.exe --file song.json --review --active-review
```

En la simulación con 951 solicitudes y LambdaMART, las primeras 25 revisiones cubrieron diez artistas en lugar de dos. Entre las primeras 100 había 55 errores de edición con la cola activa y 57 con la anterior. Entre las primeras 200 había 101 y 100, respectivamente. Se ganó diversidad. No se demostró una reducción sostenida del trabajo de revisión.

Las teclas `a` y `x` guardan la aceptación o el rechazo. Para aprender preferencias relativas se necesita al menos una grabación aceptada y otra rechazada para la misma canción, con sus atributos. El archivo actual no contiene pares completos. El entrenamiento manual conserva el último voto de cada grabación y separa los artistas entre entrenamiento, calibración y prueba. Se ejecuta explícitamente, sin reemplazar los pesos activos.

## Reproducción

Las herramientas de entrenamiento usan el grupo opcional `comparison`. Los comandos de audio usan los pesos locales, FFmpeg y el ejecutable de Chromaprint. El control de voz utiliza las voces Sabina y Zira de Windows.

```powershell
python -m tools.train_lambdamart .pytest_cache/library docs/evaluaciones/modelos/ranker.lambdamart.experimental.json
python -m tools.evaluate_review .pytest_cache/library docs/evaluaciones/modelos/ranker.lambdamart.experimental.json review.json
$models = "$HOME\.cache\ytdl\audio-models"
.\tools\audio_controls.ps1 -Directory .pytest_cache/audio-controls
.venv\Scripts\python.exe -m tools.evaluate_acoustic .pytest_cache/audio-controls $models audio.json --audio-python "$models\venv\Scripts\python.exe"
.venv\Scripts\python.exe -m pytest -q
```

Cuando existan suficientes pares humanos, el comando de entrenamiento será `python -m tools.train_lambdamart selection-rules.json ranker.humano.json --feedback`.

Pasaron 904 pruebas automáticas, incluidas 19 nuevas. Ruff y mypy terminaron sin errores en los módulos revisados.
