# Tercera fase · Recuperación, aprendizaje y evaluación

13 de diciembre de 2026 · [Mediciones](resultados/resultados_fase3.json) · [Pesos experimentales](modelos/ranker.duration.experimental.json) · [Pruebas](../../tests/test_phase3.py)

## Cambios activos

- La búsqueda combina las posiciones de las consultas, las fuentes y la segunda ronda **antes del recorte final** mediante Reciprocal Rank Fusion. Cada familia de consultas equivalentes aporta su mejor posición por fuente. Se reservan los primeros resultados de cada consulta y las entradas de catálogo. El resto del presupuesto se reparte por puntuación global. La clave de caché cambió para evitar reutilizar resultados ya recortados.
- El índice local contiene **8.493 entradas de 153 artistas**. Se excluyeron artistas con identidad ambigua y 26 IDs que aparecen bajo títulos diferentes dentro de un mismo álbum. El programa calcula la frecuencia de cada palabra sobre títulos distintos del artista. Si falta el catálogo, usa el repertorio del lote y, en última instancia, los candidatos disponibles.
- Cuando la búsqueda habitual queda sin una coincidencia sólida, se intenta recuperar la pista desde el índice. El título debe corresponder a la petición y el artista debe figurar como intérprete principal en el índice. Los filtros de versión, duración y correcciones siguen vigentes. Con `--deep-search` se puede completar la consulta en YouTube Music.
- La CLI busca `artist-index.local.json` en el directorio de trabajo. El archivo generado queda fuera de Git. Se puede indicar otro con `--artist-index` o desactivarlo con `--no-artist-index`. Es una copia local de los catálogos guardados y puede quedar desactualizada.
- Cada aceptación o rechazo manual en `--review` queda en el historial de `selection-rules.json`, incluso sin registro JSONL. La decisión vigente se aplica al artista, canción, plataforma e ID. Si un video de YouTube aceptado desaparece de los resultados, el buscador puede recuperar sus metadatos por ID. Las correcciones se conservan aunque cambie el archivo de audio. Conviene incluir el archivo de reglas en las copias de seguridad.

## Qué recupera el índice

Se retiró deliberadamente el ID esperado de la búsqueda inicial de 965 peticiones de prueba y se dejó disponible el álbum solicitado en el catálogo local. El buscador recuperó los 965 IDs. **964 llegaron al primer puesto** y una pista de 39 segundos quedó fuera por el mínimo de 60. Esta prueba verifica el mecanismo de recuperación cuando el catálogo contiene la respuesta y el álbum se conoce. Las etiquetas proceden del mismo catálogo y no permiten extrapolar ese resultado a búsquedas abiertas.

En las **11 búsquedas históricas con 483 candidatos**, siguieron pasando tres solicitudes al modelo. Ambos selectores eligieron [«De Gloria en Gloria» de Marcos Witt](https://www.youtube.com/watch?v=E_ryat31qT8) y «Majestuoso Poderoso». Las otras nueve siguen en revisión. No apareció evidencia suficiente para tratar «Alza Tus Ojos» como «Alza Tu Voz», un popurrí como «El Shaddai» o un concierto completo como «Fuego». Solo la primera selección de Marcos Witt tenía IDs de referencia. La captura histórica ya estaba recortada, así que el efecto de la fusión anterior al recorte se comprobó por separado con listas controladas.

## Comparación de clasificadores

Se usaron **1.826 peticiones construidas con metadatos reales de álbumes**. Se separaron los artistas entre entrenamiento (769 peticiones, 20 artistas), calibración (92, 10) y prueba (965, 10). Cada lista contiene lanzamientos de título e intérprete coincidentes. En esta comparación el algoritmo recibe una duración de referencia y desconoce el álbum objetivo. Se aplicó a la duración una variación determinista de hasta 3 segundos para simular diferencias entre fuentes. En 14 peticiones el filtro descartó la respuesta válida. Se compara el primer puesto de las mismas 951 listas restantes antes de la decisión del modelo.

| Método | Primer puesto correcto | Porcentaje | Brier por candidato |
|---|---:|---:|---:|
| Heurística | 703/951 | 73,92 % | — |
| Regresión logística | 723/951 | 76,03 % | 0,15352 |
| LightGBM | 749/951 | 78,76 % | 0,13736 |
| XGBoost | 749/951 | 78,76 % | 0,13743 |

Una puntuación Brier menor indica menor error cuadrático medio de las probabilidades. Cada modelo se calibró por separado. El nuevo atributo de proximidad de duración conserva diferencias que antes se perdían al agrupar todas las desviaciones de hasta cuatro segundos.

| Duración de referencia en prueba | Heurística | Regresión con los mismos pesos |
|---|---:|---:|
| Exacta, tomada del propio catálogo | 676 | 902 |
| Variación de hasta 3 s | 703 | 723 |
| Variación de hasta 10 s | 627 | 604 |
| Sin duración | 447 | 447 |

La duración exacta aporta una pista excepcionalmente fuerte porque procede de la misma ficha que la etiqueta. Al aumentar el error, la regresión pierde 23 aciertos frente a la heurística. **Los pesos aprendidos quedan desactivados por defecto**. La regresión se puede probar con `--selection-ranker docs/evaluaciones/modelos/ranker.duration.experimental.json`. Los árboles se evaluaron en el experimento. Aún falta una muestra independiente con correcciones de usuarios y referencias de duración externas.

## Decider y Kev locales

Se usaron `Mapika/decider-4b@v2` y `jaredpalmer/kev-4b@v1.0` en GPU. Cada modelo recibió el mismo manifiesto de 205 casos. Se invirtieron las 15 listas con varios candidatos, para un total de 220 ejecuciones del selector por proveedor. Cada proveedor recibió 204 peticiones de inferencia y 539 preguntas. Se verificaron el SHA-256 del manifiesto y los ID de los candidatos evaluados. La depuración posterior de 26 IDs cambió cinco listas de repertorio, sin alterar los candidatos, sus puntuaciones ni las etiquetas de las pruebas locales.

Los dos selectores acertaron los **20 controles** de identidad, versión, créditos y abstención. Ninguna selección cambió al invertir las listas. No se usó Jev ni se descargó o escuchó audio.

### Calibración para identificar una edición

El ensayo presentó una sola candidata por vez, alternando entre el álbum de referencia y otro álbum de la misma canción y artista. La referencia era orientativa. Una regla de álbum explícita del usuario ya exige coincidencia. Se ajustó una curva logística por modelo con 76 ejemplos y se evaluó sobre 98 de otros diez artistas, con 49 positivos y 49 negativos. Se simuló exigir una probabilidad calibrada de al menos 0,50 además de los filtros previos.

| Proveedor | Ediciones incorrectas aceptadas antes → después | Correctas conservadas | Brier inicial → calibrado |
|---|---:|---:|---:|
| Decider | 46 → 0 | 49/49 | 0,27330 → 0,00392 |
| Kev | 49 → 0 | 49/49 | 0,25293 → 0,00380 |

El álbum ya participa directamente en la puntuación y define la etiqueta de este ensayo equilibrado. El resultado mide esa tarea específica. **Estos coeficientes no se aplican a las descargas habituales**. No se puede deducir de este ensayo la probabilidad de que una persona acepte un cover, una adaptación o una grabación con créditos incompletos.

### Aprendizaje con revisiones humanas

El archivo actual contiene un rechazo histórico sin los atributos de la decisión original. Hay cero muestras humanas completas para ajustar un modelo fiable. Se comprobó el flujo de entrenamiento con datos simulados en un directorio temporal. El entrenamiento real requiere etiquetas positivas y negativas en particiones independientes por artista. Se conserva la última decisión por solicitud y grabación. No se consideran negativas las demás candidatas ni se usa una descarga automática como etiqueta positiva.

Con revisiones suficientes, `tools.train_selection --feedback` entrena el clasificador y `tools.acceptance --feedback` calibra la aceptación humana por proveedor, modelo y versión de preguntas. La CLI solo informa `acceptance_probability` con una calibración humana compatible. La estimación no cambia los vetos. El campo histórico `decision_probability` sigue representando la puntuación del selector. El campo `calibrated_probability` corresponde al clasificador opcional de candidatos.

## Reproducción

Las herramientas de entrenamiento usan el grupo opcional `comparison`. Los comandos utilizan la captura y los catálogos locales de la fase anterior. Los dos servidores de inferencia se pueden ejecutar por turnos, con `--port` si se usan puertos distintos de los predeterminados. Para comparar los resultados se debe conservar el mismo archivo de entrada entre ejecuciones.

```powershell
python -m tools.artist_index .pytest_cache/library artist-index.local.json
python -m tools.recovery_trial .pytest_cache/library artist-index.local.json recuperacion.json
python -m tools.catalog_experiment .pytest_cache/library docs/evaluaciones/modelos/ranker.duration.experimental.json --jitter
python -m tools.phase3_manifest .pytest_cache/live.json .pytest_cache/library artist-index.local.json casos.json
python -m tools.benchmark_recordings decider.json --frozen casos.json --provider decider
python -m tools.benchmark_recordings kev.json --frozen casos.json --provider kev
python -m tools.acceptance comparacion.json --benchmarks decider.json kev.json
python -m pytest -q
```

Para el historial humano, sustituir el identificador de modelo por el que figure en las revisiones del proveedor elegido.

```powershell
python -m tools.train_selection selection-rules.json humano.json --feedback
python -m tools.acceptance aceptacion.json --feedback selection-rules.json --provider decider --model decider-4b-v2
```

Pasaron **885 pruebas**. Ruff y mypy no detectaron errores en los módulos revisados. Los servidores locales de prueba se cerraron y se conservaron la biblioteca de audio, las listas de canciones y las correcciones existentes.
