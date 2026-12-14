# Fase 9 · Recuperación y comparación de grabaciones

14 de diciembre de 2026 · [Comparación de 325 solicitudes](comparacion.csv) · [Métricas y cambios por fila](metricas.json) · [Títulos corregidos](adj9.csv) · [Caso Marcos Witt](witt9.csv)

## Resultados

Se repitieron las 95 solicitudes con referencia de catálogo y las 230 solicitudes originales de la fase 8, incluidas las 12 que se resolvieron después. Se conservaron los títulos y candidatos de la prueba inicial para aislar el efecto de los cambios. Los nuevos resultados se comparan con los [registros de la fase 8](../fase8/INFORME.md).

| Prueba | Candidatos | Referencia presente | Entre los 20 primeros elegibles | Entre los 4 primeros |
|---|---:|---:|---:|---:|
| Fase 8 | 13.175 | 93/95 | 79/95 | 77/95 |
| Fase 9 con las mismas entradas | 13.175 | 93/95 | 90/95 | 88/95 |
| Fase 9 con ampliación de catálogo | 13.210 | 95/95 | 94/95 | 93/95 |

La nueva interpretación de los títulos recuperó 11 de las 14 referencias que los filtros descartaban. El catálogo rescata dos créditos de invitados y añade dos referencias ausentes. Queda una referencia descartada y otra en el quinto puesto.

| Método | Prueba | ID exacto | Otro ID | Revisión | Exactos entre elegidas |
|---|---|---:|---:|---:|---:|
| Heurística | Fase 8 | 49 | 35 | 11 | 58,3 % |
| Heurística | Fase 9 · mismos candidatos | 49 | 35 | 11 | 58,3 % |
| Heurística | Fase 9 · con catálogo | 52 | 33 | 10 | 61,2 % |
| Decider | Fase 8 | 43 | 22 | 30 | 66,2 % |
| Decider | Fase 9 · mismos candidatos | 45 | 17 | 33 | 72,6 % |
| Decider | Fase 9 · con catálogo | 50 | 11 | 34 | 82,0 % |
| Kev | Fase 8 | 46 | 22 | 27 | 67,6 % |
| Kev | Fase 9 · mismos candidatos | 46 | 17 | 32 | 73,0 % |
| Kev | Fase 9 · con catálogo | 51 | 11 | 33 | 82,3 % |

**Cómo leer los datos.** El ID exacto identifica la publicación de referencia. Un video alternativo puede contener el mismo audio. Las cifras de la última columna se calculan únicamente sobre las decisiones automáticas. El denominador de los aciertos totales es siempre 95. Las 230 solicitudes sin referencia inicial se evalúan aparte. La muestra sirvió para desarrollar estos cambios y el índice usado en la ampliación comparte datos con el catálogo de referencia. El resultado es una prueba de regresión sobre casos conocidos, con riesgo de sobreestimar el rendimiento en artistas nuevos.

Con los mismos candidatos, Decider ganó las filas 90 y 753, «Alguien» y «Amanece». Kev mantuvo sus 46 aciertos y dejó cinco decisiones adicionales para revisión. Con la ampliación, Decider ganó siete identificadores frente a la fase 8 y Kev ganó cinco. Ninguno perdió una coincidencia previa. Los dos acertaron «Samuel» con el crédito completo. La heurística acumuló 52 coincidencias, una más que Kev, y eligió 33 IDs alternativos. La diferencia entre modelos es demasiado pequeña para cambiar el proveedor predeterminado. Todas las elecciones fueron estables al invertir el orden de entrada.

## Cambios en el descargador

- Se eliminan comillas, etiquetas finales y descripciones como «Video oficial» al comparar títulos. La comprobación de versiones conserva el texto original. Así se recuperan «Amanece», «Salmo 5» y «Hombres de Dios».
- Los créditos del tipo «Artista ft. Invitado - Canción» se separan del nombre de la obra. Si falta un invitado se puede completar desde la misma publicación del catálogo cuando coinciden el título base, el intérprete y una duración a cinco segundos o menos. Se conserva el título visible del video y se comprueban los conflictos de álbum y de identificador del artista.
- Se distingue el campo de álbum en un video individual de un disco completo. La excepción exige un título independiente que coincida y dura como máximo doce minutos. Los avisos explícitos de álbum completo siguen vetados. Una barra entre título e intérprete se admite. Si separa dos obras, se evita elegir el popurrí para una petición individual.
- El índice local propone una reformulación si el título tiene las mismas palabras en distinto orden o una abreviación inicial suficientemente larga y única. Los prefijos solo sirven para buscar y revisar. Se conservan los números de edición y las restricciones del usuario. Se mantiene el máximo de dos consultas de refinamiento y se evita reutilizar búsquedas de la versión anterior.
- Las alternativas locales de una coincidencia sólida deben compartir título, álbum y duración compatible. Se mantiene la fusión de resultados por identificador y se evita repetir el voto del mismo catálogo.

## Límites observados

«Ilumina» (789) tiene un video de referencia de 227 segundos y el índice indica 326. El título incluye el año y repite el nombre de la obra. Se conserva el descarte por título débil. «Más Que Un Anhelo» (849) aparece en quinto lugar entre varias publicaciones. En ambos casos conviene comparar grabaciones antes de priorizar un ID concreto.

De las 230 solicitudes inicialmente pendientes, 25 llegaron a inferencia por modelo. Decider propuso siete opciones y Kev doce. La reformulación recuperó nombres como «Aunque a Veces» y «Tú Eres Rey - En Vivo», pero conservar la petición original sigue limitando la selección. Las preferencias del usuario y la lista musical permanecen intactas. En el control con las solicitudes corregidas, ambos modelos eligieron los tres IDs documentados de tres posibles. Para «De Gloria en Gloria» eligieron `E_ryat31qT8` tanto en la búsqueda histórica como al añadir expresamente la versión portuguesa, la remasterización y la instrumental.

## Método y reproducción

Decider 4B v2 y Kev 4B v1.0 se ejecutaron de forma local en CUDA con sus pesos ya instalados. Kev usó la misma configuración compatible de la fase 8, con `KEV_FUSED`, `KEV_CUDA_GRAPHS` y `KEV_PREFIX_CACHE` desactivados. La búsqueda adicional consultó únicamente metadatos musicales públicos. No se usó Jev ni se descargó audio.

1. El primer ensayo usa el [manifiesto original](../fase8/candidatos.json.gz) en orden normal e inverso, sin reutilizar respuestas. Se comprobaron los identificadores de las solicitudes, la huella SHA-256 y las listas de preselección. Tras detectar que una barra también puede separar artista y título, se repitieron con Decider las dos filas afectadas, 912 y 1107, y se incorporaron sus resultados en ambos órdenes. Kev y la heurística ya usaron la corrección.
2. El ensayo incremental conservó todos los candidatos y añadió resultados de seis reformulaciones reales y del índice local. Se agregaron 35 candidatos y cambiaron 26 conjuntos, incluidos los que recibieron metadatos adicionales. Solo se repitieron esos 26 con los tres métodos. Las otras 299 solicitudes conservan su resultado de la fase 9. Esta ampliación mide el efecto de añadir información a la captura histórica. Una búsqueda desde cero puede devolver otro orden o perder candidatos anteriores.
3. Se repitieron por separado las doce solicitudes revisadas y el control de cuatro versiones de «De Gloria en Gloria». Los resultados de esos controles se excluyen de los totales principales.

Desde la raíz, este comando regenera los CSV y las métricas con los [resultados locales guardados](resultados.json.gz), sin red ni GPU.

```powershell
.venv/Scripts/python.exe -m tools.phase9_results auditoria_song/fase9
```

Para una nueva ejecución, crea una carpeta vacía de resultados. Repite el bloque con `heuristic`, `decider` y `kev`, iniciando el servidor local correspondiente en el puerto 8010 para Decider o 8009 para Kev. Se puede añadir `--port` para otro puerto.

```powershell
$py = ".venv/Scripts/python.exe"
$provider = "decider"
$out = ".pytest_cache/repeticion9"
New-Item -ItemType Directory -Path $out -Force | Out-Null
& $py -m tools.phase8_manifest auditoria_song/fase8 --adjusted "$out/ajustes.json"
& $py -m tools.benchmark_recordings "$out/phase9-$provider.json" --provider $provider --frozen auditoria_song/fase8/candidatos.json.gz
& $py -m tools.benchmark_recordings "$out/catalog9-$provider.json" --provider $provider --frozen auditoria_song/fase9/ampliacion.json.gz
& $py -m tools.benchmark_recordings "$out/adj9-$provider.json" --provider $provider --frozen "$out/ajustes.json"
& $py -m tools.benchmark_recordings "$out/witt9-$provider.json" --provider $provider --frozen auditoria_song/fase8/control.json
```

Con las tres ejecuciones completas, `tools.phase9_results auditoria_song/fase9 --runs .pytest_cache/repeticion9` sustituye el archivo de resultados y las tablas. Para repetir la búsqueda pública se puede usar `tools.phase9_capture .pytest_cache/otra-ampliacion.json.gz --index artist-index.local.json`. Conserva la [ampliación original](ampliacion.json.gz) para comparar siempre las mismas entradas.
