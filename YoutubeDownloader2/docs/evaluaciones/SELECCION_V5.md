# Selección de grabaciones v5

12 de diciembre de 2026 · [Diagnóstico de partida](ESTADO_SELECCION.md) · [Resultados por caso](resultados/resultados_seleccion_v5.json) · [Regresiones](../../tests/test_selection_gaps.py)

**Resultado principal.** Kev 4B y Decider 4B seleccionaron [De Gloria en Gloria de *Tú y Yo*](https://www.youtube.com/watch?v=E_ryat31qT8) en los dos órdenes de la búsqueda guardada. Cuando se les ofrecieron cuatro ediciones distintas y faltaba una referencia para decidir, ambos se abstuvieron. Al indicar *Tú y Yo (En Vivo)*, los dos eligieron la publicación esperada.

## Qué cambió

1. **Grabación e intérprete.** Se conservan los alias Unicode y los invitados solicitados. Se comparan títulos, álbumes, duración, créditos, roles e identificadores disponibles. Un crédito secundario sin evidencia suficiente pasa a revisión. Dos lanzamientos con el mismo título dejan de considerarse intercambiables por compartir el artista. Entre una edición y su remasterización sin solicitar, se prioriza la primera si coinciden el artista acreditado por ID, el título y el álbum base y la duración difiere como máximo cuatro segundos. No se usa esa preferencia si se conocen IDs de grabación distintos.
2. **Preguntas.** La versión 5 distingue voz principal, dúo, invitado, autor y editor. Pregunta por traducción, alias, bilingüismo y tipo de edición cuando hay señales. Las alternativas de desempate incluyen equivalencia, ninguna e información insuficiente. Las respuestas divididas sin mayoría no autorizan elegir por posición. Los mínimos de 0,50 para título y 0,75 para resolver un crédito secundario son conservadores y provisionales. El sistema sigue admitiendo entre 8 y 17 preguntas por ejecución para cuatro candidatos.
3. **AcoustID.** Se examinan las coincidencias fuertes y se contrasta artista, versión, colaboración e ID. Una respuesta incompatible con confianza igual, superior o a menos de 0,05 de la mejor compatible provoca revisión. El margen es provisional. El ID viaja con el resultado incluso sin caché y se comprueba en los reemplazos. Los veredictos anteriores tienen una clave de caché distinta. Las pruebas de esta parte usaron respuestas simuladas.
4. **Búsqueda.** RRF acumula votos entre rondas por fuente y familia de consulta. Se conserva la mejor posición de las consultas equivalentes. Las palabras se ponderan por frecuencia en los títulos del artista del lote, con respaldo en los candidatos si no se conoce el repertorio. Las capturas nuevas conservan las listas antes del recorte para poder volver a fusionarlas.
5. **Revisión y trazabilidad.** La cola incluye búsquedas sin archivo y conflictos después de una huella positiva. La aceptación humana se registra por separado. Las reglas conservan el canal asociado a la corrección aunque cambie el archivo. El registro opcional en JSONL une selección, resultado y corrección mediante `decision_id`. Para registrar los tres, usar el mismo archivo en descarga y revisión. La interfaz muestra puntos sobre 100 y distingue la estabilidad de una sola ejecución de la medida con varias.
6. **Rendimiento.** Se desglosan catálogo, recuperación, ordenación, inferencia, verificación y espera en cola. En 200 ordenaciones de 40 candidatos en caliente, la mediana fue de 1,025 ms y el p95 de 1,602 ms. Se conserva Python.

## Pruebas con los modelos reales

Usé una RTX 5060 Ti con los pesos locales de `jaredpalmer/kev-4b@v1.0` y `Mapika/decider-4b@v2`. Comparé una copia del selector anterior con el actual. Los servidores solo escucharon en la interfaz local. Jev quedó excluido por petición del usuario. No se enviaron solicitudes de inferencia a servicios alojados.

| Escenario | Antes, Kev | Antes, Decider | Ahora, ambos |
|---|---|---|---|
| Búsqueda guardada de «De Gloria en Gloria» | Tú y Yo | Tú y Yo | Tú y Yo |
| Ediciones en conflicto sin referencia | Cambiaba entre 234 s y 148 s al invertir | Elegía la publicación del álbum japonés | Revisión |
| Álbum explícito *Tú y Yo (En Vivo)* | Correcta | Correcta | Correcta |
| Solo instrumental | Revisión | Revisión | Revisión |
| Artista solicitado solo como invitado | Aceptaba | Aceptaba | Revisión |
| Dos publicaciones con el mismo ID de grabación de prueba | Cambiaba de publicación | Cambiaba de publicación | Misma publicación en ambos órdenes |

Se ejecutaron los dos órdenes de 11 búsquedas con 483 candidatos y cinco controles. El caso de invitado y el ID común de reedición son controles construidos. Los filtros de la aplicación descartaron algunos casos antes de llegar a la inferencia. En la versión nueva, por modelo y por orden, tres búsquedas y tres controles llegaron al modelo. Los demás se resolvieron mediante reglas.

- **Búsquedas originales.** Ambos seleccionaron «De Gloria en Gloria» y «Majestuoso Poderoso», y dejaron nueve en revisión. Antes Kev también aceptaba «Oh Fuego Ven». El crédito disponible para esta última resultó insuficiente. Solo «De Gloria en Gloria» tenía IDs de referencia. No hay base para inferir la precisión general.
- **Prueba adicional de conservación.** Seleccioné una petición de cada uno de 40 artistas del catálogo con el álbum indicado. Después del filtro quedó una candidata por artista. Los dos modelos conservaron las 40 en ambos órdenes. El p95 de la primera pasada fue 341 ms para Kev y 281 ms para Decider, sin búsqueda de red ni descarga. Esta prueba solo mide aceptación de positivos conocidos.
- **Orden y títulos.** Los 24 órdenes posibles de las cuatro publicaciones con respuestas simuladas iguales terminan en revisión sin referencia. Con álbum explícito se conserva el ID solicitado. El título exacto ganó los 77 pares adversos derivados de 1.905 títulos.
- **RRF.** Los valores 10, 30 y 60 dieron las mismas tres selecciones heurísticas en la captura histórica. Solo una búsqueda tenía IDs etiquetados y la captura antigua ya había recortado las listas. Se conserva 30. Los ensayos de fusión antes del recorte usan listas controladas.

## Entrenamiento y calibración

Construí 1.831 peticiones a partir de los listados reales de álbumes ya guardados. Cada caso agrupa publicaciones con el mismo título e intérprete. La etiqueta es el ID de la publicación del álbum indicado. Se excluyen IDs compartidos entre álbumes y objetivos con varias respuestas en el mismo álbum. El algoritmo recibe la duración de la pista de referencia. La evaluación mide recuperación de la publicación del álbum, sin evaluar voz ni autenticidad por escucha.

Los artistas están separados entre entrenamiento (771 solicitudes, 20 artistas), calibración (92, 10) y prueba (968, 10). Se usó calibración logística independiente. En 954 de las 968 solicitudes de prueba sobrevivió una respuesta válida al filtro. Las otras 14 se excluyen de la comparación de ordenación y cuentan como fallos de recuperación. Para comparar a igual cobertura, se mide el primer puesto de las mismas 954 listas antes de la abstención y del modelo de decisión.

| Método | Aciertos en primer lugar | Brier por candidato, menor es mejor |
|---|---:|---:|
| Heurística | 679/954 | Sin calibrar |
| Regresión logística | 680/954 | 0,16523 |
| LightGBM | 680/954 | 0,16533 |
| XGBoost | 680/954 | 0,16537 |

**Decisión de despliegue.** Los tres métodos aprendidos solo mejoran un caso. Los [pesos logísticos experimentales](modelos/ranker.catalog.experimental.json) quedan disponibles mediante `--selection-ranker` y desactivados por defecto. El catálogo proporciona etiquetas de edición y duración muy informativas. Antes de activar los pesos hacen falta correcciones humanas de búsquedas reales con covers, homónimos y casos sin respuesta correcta. La cifra sobre 100 del modelo de decisión sigue siendo una puntuación. La calibración del clasificador de catálogo no se extrapola al modelo de decisión.

## Verificación del código

Pasaron 844 pruebas en 85,11 s, entre ellas 19 regresiones nuevas. Ruff pasó en el núcleo, las herramientas y las pruebas. Mypy pasó en 53 archivos con Python 3.14. Los servidores locales de prueba se cerraron. Las listas y los archivos de música se conservaron intactos.

## Repetición

Desde la raíz en PowerShell. La captura histórica y los listados de álbumes locales están en la caché de trabajo. El informe JSON conserva los resultados aunque se limpie esa caché. Para nuevas capturas se puede usar `tools.replay_selection --capture candidatos.json` y sustituir el nombre del archivo de entrada. Los resultados de búsquedas nuevas pueden cambiar.

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest -q
.venv\Scripts\python.exe -X utf8 -m tools.audit_selection_gaps
.venv\Scripts\python.exe -X utf8 -m tools.replay_selection --input .pytest_cache/live.json --sweep
```

Con el servidor local correspondiente iniciado, se puede usar `--port` para cambiar el puerto. Para repetir la prueba de 40 artistas, añadir `--catalog-directory .pytest_cache/library`.

```powershell
.venv\Scripts\python.exe -X utf8 -m tools.benchmark_recordings .pytest_cache/live.json kev.json --provider kev
.venv\Scripts\python.exe -X utf8 -m tools.benchmark_recordings .pytest_cache/live.json decider.json --provider decider
```

Para repetir el entrenamiento se requieren las dependencias opcionales del grupo `comparison`.

```powershell
.venv\Scripts\python.exe -X utf8 -m tools.catalog_experiment .pytest_cache/library docs/evaluaciones/modelos/ranker.catalog.experimental.json
```
