# Fase 8 · Validación de la selección musical

14 de diciembre de 2026 · [Buscador](../index.html) · [Revisión de las 230](revision_230.csv) · [Comparación completa](comparacion.csv) · [Métricas](metricas.json)

Se buscaron las 230 solicitudes que quedaban sin resolver. Las fuentes permitieron incorporar **12 títulos e intérpretes** a [song.verificado.json](../song.verificado.json). Hay 1.325 entradas verificadas por metadatos, [218 pendientes](../pendientes.csv) y 10 copias o secciones agrupadas. Se conservan las 1.313 entradas previas y `song.json` permanece intacto.

La verificación de un título acredita que el intérprete tiene una obra compatible. Identificar la edición original requiere evidencia adicional. No se descargó ni escuchó audio, no se fijaron videos de terceros como originales y no se modificaron las reglas humanas.

## Qué se incorporó

| Fila | Artista | Título para buscar | Evidencia y límite |
|---|---|---|---|
| 530 | Oscar Ruíz | Aunque a Veces | [El cancionero](https://acordes.lacuerda.net/oscar_ruiz/aunque_a_veces) contiene la frase de la solicitud. [Pista de Estoy Agradecido](https://www.youtube.com/watch?v=j8_M-qDkeDI). |
| 642 | Ricardo Quinteros | Sopla en Mí | [Disco del artista](https://www.ricardoquinteros.com/diosasombroso/tienda/sopla-en-mi.html), [cancionero](https://www.cifraclub.com.br/ricardo-quinteros/sopla-en-mi/) y publicación individual. Edición por revisar. |
| 740 | Vino Nuevo | Digno Eres | El orden de «Eres Digno» cambia en [YouTube](https://www.youtube.com/watch?v=3YjdiwauuQE) y [Amazon](https://music.amazon.com.mx/tracks/B008O4D254). Ambos indican el mismo álbum. |
| 908 | Jaime Murrell | Todo Mi Corazón | [Te Pido la Paz](https://open.spotify.com/intl-es/album/5Kiw5VL4srEAQZI87MUbgl) y recopilación. |
| 909 y 918 | Jaime Murrell | Adorémosle · Déjame Que Te Alabe | [Registro del CD Vida 2357](https://www.copyrightencyclopedia.com/el-final-de-nuestro-amor-and-3-other-selections-mi-fuerza-y/) y [pistas 9 y 13](https://jmigueba.blogspot.com/2015/08/jaime-murrell-dejame-que-te-alabe-1997.html). |
| 912 | Jaime Murrell | En Tu Presencia | [Recopilación](https://www.fullmusicacristiana.net/jaime-murrell/lo-mejor-de-jaime-murrell/en-tu-presencia) y [crédito como invitado](https://music.amazon.com/tracks/B0FJG358PH). Revisar la edición. |
| 1135 | Danilo Montero | Tú Eres Rey - En Vivo | «Rey Eres Tú» se interpretó como la [tercera pista](https://www.cifraclub.com.br/danilo-montero/discografia/eres-tu-en-vivo-2005/) de [Eres Tu](https://www.youtube.com/watch?v=Ejmni7Ye3Ns). |
| 1371, 1422 y 1426 | Los Clarines del Rey | Rey de Israel · La Novia Celestial · Maestro de Galilea | [Pista inicial del volumen 7](https://www.youtube.com/watch?v=548yl4J2KqI), [volumen 25](https://musicacristianavip.net/los-clarines-del-rey/album/vol-25-la-novia-celestial/) y [pista inicial del volumen 8](https://www.youtube.com/watch?v=7FJLPKlRtwc). Hay publicaciones individuales de terceros. |
| 1531 | Hermanos Devia | Tan Necesario Eres Tú | [Interpretación en concierto](https://www.youtube.com/watch?v=ymEIKYsqdIM) y [otra publicación](https://www.youtube.com/watch?v=yFh3qh1a9DI). Queda por verificar una edición de estudio. |

Las filas 530, 740, 1135 y 1371 contienen interpretaciones del título solicitado. Conviene revisar primero esas cuatro y las cuatro respaldadas por fuentes secundarias. En el buscador se identifican con el filtro «Fase 8». Las fuentes por fila están en [la auditoría](../auditoria.csv).

## Prueba con las solicitudes originales

Se congelaron [13.175 candidatos](candidatos.json.gz) de YouTube y YouTube Music. De ellos, 9.795 corresponden a las 230 solicitudes pendientes y 3.380 a 95 referencias. Se consultó el índice local en la búsqueda. En la selección se omitieron las respuestas esperadas, las reglas del usuario y las pistas de álbum y duración de referencia. El campo `previous` representa el primer resultado de la captura, sin implicar que se haya descargado.

El conjunto de [636 referencias](referencias.json) de 32 artistas cruza el título, el crédito y el álbum de la auditoría y el índice de catálogo, y exige enlaces de YouTube y Apple con identificadores únicos. La [muestra](muestra.json) usa hasta tres títulos por artista, ordenados mediante SHA-256 del ID, con inclusión expresa del caso de Marcos Witt. Es una referencia de catálogo. Puede haber varias publicaciones válidas de una misma interpretación.

| Selección en las 95 referencias | ID exacto | Otro ID | Revisión | Exactos entre elegidos |
|---|---:|---:|---:|---:|
| Heurística anterior · 9aab019 | 49 | 35 | 11 | 49/84 (58,3 %) |
| Heurística actual · fce3b7c | 49 | 35 | 11 | 49/84 (58,3 %) |
| Actual con Decider | 43 | 22 | 30 | 43/65 (66,2 %) |
| Actual con Kev | 46 | 22 | 27 | 46/68 (67,6 %) |

**La heurística recuperó más IDs exactos en total.** Kev logró la mayor proporción de coincidencias entre las selecciones automáticas. Una publicación con otro ID podría contener el mismo audio. La diferencia de tres casos entre los modelos es pequeña y no justifica cambiar el proveedor predeterminado. Las dos revisiones del código eligieron lo mismo en las 325 solicitudes. Esta comparación aísla la selección sobre resultados fijos y deja fuera los cambios de red, caché y análisis acústico.

Se recuperaron 93 de los 95 IDs. Los filtros excluyeron 14 de ellos. En nueve casos se consideró débil el título, en dos se consideró ausente, en dos faltó corroborar al invitado y en uno se detectó un álbum completo. Quedaron 79 entre los primeros veinte y 77 entre los primeros cuatro. La columna «Etapa» de [comparacion.csv](comparacion.csv) identifica cada caso. En 11 de los 93 la duración publicada difiere en más de cinco segundos de la del índice. Al restringir el análisis a los 82 restantes, los conteos de aciertos siguen siendo 49, 43 y 46. Ese control de sensibilidad tampoco certifica identidad acústica.

| Solicitudes sin referencia inicial | Propuestas | Revisión | Canciones evaluadas por el modelo¹ | Preguntas |
|---|---:|---:|---:|---:|
| Heurística actual | 21 | 209 | 0 | 0 |
| Decider | 8 | 222 | 25 | 119 |
| Kev | 12 | 218 | 25 | 115 |

¹ Número de solicitudes distintas que llegaron a inferencia en la pasada normal. Las otras 205 no superaron la preselección. En las referencias llegaron 94 de 95 a cada modelo. Decider recibió 817 preguntas y Kev 801. En las 325 solicitudes se repitió la selección con el orden de entrada invertido y sin reutilizar respuestas. Ningún método cambió su elección. El orden de entrada puede normalizarse de nuevo al clasificar.

Las ocho propuestas comunes incluyen dos incorporaciones, «Digno Eres» y «Todo Mi Corazón». Las otras seis siguen pendientes. En la fila 848 ambos eligieron «A Sus Pies», pero «Estar a Tus Pies» también encaja. En la 1063 seleccionaron un video de terceros llamado «Esperando En Ti». La [lista del disco](https://www.youtube.com/watch?v=VFacjLP2tTE) contiene ocho temas y ninguno lleva ese título. Las filas 466, 786, 867 y 1044 tienen dudas de edición, pista individual o crédito. «Alza Tu Voz», «Cuán Grande» y «El Shaddai» se quedaron sin opciones elegibles antes de inferencia.

## Dos controles independientes

- **[Títulos revisados](ajustes.csv).** Se repitieron las doce solicitudes sobre sus mismos candidatos. En las tres con ID de catálogo contrastable, ambos modelos pasaron de 1/3 a 3/3. La mejora se concentra en Oscar Ruíz y Danilo Montero. Este diagnóstico se diseñó después de ver los casos y no estima el rendimiento general. Los nueve títulos restantes siguen sin un ID único de referencia.
- **[De Gloria en Gloria](control.csv).** Ambos modelos eligieron [la versión en español](https://www.youtube.com/watch?v=E_ryat31qT8) en la captura real. Como allí no figuraba [la versión portuguesa](https://www.youtube.com/watch?v=0O2XfbxNIPc), se repitió el caso con las cuatro opciones de `tests/selection_cases.json`, incluidas la remasterización y la instrumental. Volvieron a elegir el mismo ID en los dos órdenes, sin usar el veto guardado del usuario.

## Qué queda pendiente

Las 218 solicitudes se distribuyen en 103 sin confirmar, 64 con otro crédito, 31 posibles álbumes, 7 indicios, 6 versiones ambiguas, 6 títulos ambiguos y una colaboración. La ausencia de respaldo no demuestra que una canción no exista.

La prioridad técnica es revisar los títulos cortos con comillas, etiquetas y créditos adicionales. «Amanece» (753) se descartó pese a aparecer entre comillas y «La Vida Es» (948) se clasificó como álbum completo en un video de cuatro minutos. Conviene medir la recuperación de esos casos junto con los falsos positivos antes de cambiar los filtros.

La comprobación de `feedback_samples` encontró un veto histórico sin datos de entrenamiento y cero ejemplos humanos utilizables. La regresión logística, la calibración y los árboles requieren positivos y negativos revisados en particiones independientes por artista. Las decisiones de los modelos y los IDs alternativos no se convirtieron en etiquetas humanas.

## Reproducción

Se usaron localmente Decider 4B v2 (`49564ddc`) y Kev 4B v1.0 (`6cfce5c2`) en CUDA, con pesos en caché y acceso a Hugging Face desactivado. Para Kev se desactivaron `KEV_FUSED`, `KEV_CUDA_GRAPHS` y `KEV_PREFIX_CACHE`. La extensión FLA instalada fallaba al inicializar Triton. Se compararon decisiones, sin hacer una clasificación de velocidad. No se utilizó Jev.

Desde la raíz del proyecto, el primer comando valida los [resultados guardados](resultados.json.gz) y regenera los CSV y las métricas sin red ni GPU. El segundo ejecuta las pruebas de integridad.

```powershell
.venv/Scripts/python.exe -m tools.phase8_results auditoria_song/fase8
.venv/Scripts/python.exe -m pytest tests/test_phase8.py -q
```

Para repetir la inferencia, inicia cada servidor local por separado y ejecuta el bloque con `$provider` igual a `decider` o `kev`. Los puertos predeterminados son 8010 y 8009. Usa `--port` si el servidor escucha en otro. Usa `heuristic` para la ejecución sin modelo.

```powershell
$provider = "decider"
$dir = "auditoria_song/fase8"
$py = ".venv/Scripts/python.exe"
& $py -m tools.phase8_manifest $dir --adjusted .pytest_cache/ajustes8.json
& $py -m tools.benchmark_recordings ".pytest_cache/phase8-$provider.json" --provider $provider --frozen "$dir/candidatos.json.gz"
& $py -m tools.benchmark_recordings ".pytest_cache/adj-$provider.json" --provider $provider --frozen .pytest_cache/ajustes8.json
& $py -m tools.benchmark_recordings ".pytest_cache/witt-$provider.json" --provider $provider --frozen "$dir/control.json"
```

Para una nueva comparación histórica, descomprime el manifiesto fuera del repositorio y ejecuta el mismo benchmark heurístico en `9aab019` usando ese JSON descomprimido y el nombre `phase8-before.json`. Con los diez resultados presentes, `tools.phase8_results auditoria_song/fase8 --runs .pytest_cache` sustituye el archivo de resultados y regenera el informe tabular. El programa comprueba la huella SHA-256 del JSON, la identidad de las solicitudes, el tamaño de cada conjunto y las dos pasadas. Los totales principales se calculan sobre la pasada normal. En CSV se antepone un apóstrofo a campos que podrían interpretarse como fórmulas.

Para volver a buscar en la red, `tools.phase8_capture` admite `--ids` con [entrada.json](entrada.json) y [muestra.json](muestra.json) en dos llamadas al mismo directorio vacío. Usa `--index artist-index.local.json` para incorporar el catálogo local. Las búsquedas nuevas pueden variar. Conserva los archivos congelados al hacer experimentos.
