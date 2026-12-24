# Segunda fase · Preguntas para identificar una grabación

13 de diciembre de 2026 · [Resultados por caso](resultados/resultados_preguntas_v6.json) · [Pruebas](../../tests/test_recording_questions.py) · [Primera fase](SELECCION_V5.md)

**Decider y Kev eligieron la publicación de [«De Gloria en Gloria» de Marcos Witt en *Tú y Yo (En Vivo)*](https://www.youtube.com/watch?v=E_ryat31qT8)** al reproducir la búsqueda guardada en ambos órdenes. Con varias ediciones incompatibles y sin datos para distinguirlas, los dos dejaron la decisión en revisión. Al indicar el álbum, ambos eligieron la publicación esperada.

## Qué cambió

El selector pregunta siempre por el título principal y por el papel del artista. Para decidir si el título coincide, el modelo recibe el título y sus alias. Para distinguir al intérprete de un compositor o invitado, recibe los créditos y el canal. El [extractor de evidencia](../../ytdl_core/question_evidence.py) busca hasta tres fragmentos relevantes por pregunta entre los primeros 8.192 caracteres de la descripción y limita cada nota a 360 caracteres. Así puede recuperar un crédito situado después de una introducción larga.

El [selector v6](../../ytdl_core/recording.py) añade preguntas según los indicios disponibles.

| Indicio | Pregunta que debe resolver |
|---|---|
| Otro idioma o un título alternativo con riesgo de adaptación | ¿Se tradujo la interpretación, solo el título o se canta en dos idiomas? |
| Pista, cover o popurrí | ¿Se oye la interpretación vocal solicitada de una sola canción? Una grabación en vivo también puede ser instrumental. |
| Reedición, remezcla o nueva grabación | ¿Es la misma interpretación, una remasterización, una mezcla distinta o una regrabación? |
| Duración anómala o mención de extracto | ¿La descripción identifica un recorte o una grabación completa? |

Un crédito explícito de otra voz principal impide la selección automática. Si la descripción señala una adaptación o una remezcla no solicitada, una respuesta ambigua puede dejarla en revisión. Cuando hay una duración de referencia y la pista es **más de 25 segundos y más del 15 % más corta**, se pide revisión salvo que se haya solicitado un recorte. Es un criterio conservador. Una referencia de otra edición podría descartar una grabación legítima.

En un empate estrecho entre dos finalistas distintos, el modelo recibe las dos posiciones posibles en una misma petición adicional. Se exige mayoría superior al 50 % y coincidencia de los votos tras corregir el orden, incluidas las repeticiones. Puede indicar equivalencia, ninguna o falta de información. El selector evita resolver por posición un desacuerdo o una falta de evidencia. Si el presupuesto deja fuera una alternativa distinta con igual o mejor puntuación heurística, se pide revisión salvo que ya haya preferencia fundada por el original.

## Comparación con los modelos locales

Se usaron `Mapika/decider-4b@v2` y `jaredpalmer/kev-4b@v1.0` en GPU local. Se comparó el selector v5 con v6 sobre los mismos **14 casos construidos con metadatos**, con un candidato por caso. Los seis positivos incluían un alias traducido, una versión bilingüe y una remasterización. Los ocho negativos incluían créditos contradictorios, una pista sin voz, una remezcla en vivo, una adaptación y grabaciones cortas.

| Modelo | Aciertos v5 → v6 | Aceptaciones incorrectas v5 → v6 | Positivos conservados en v6 |
|---|---:|---:|---:|
| Decider | 8 → 14 | 6 → 0 | 6 de 6 |
| Kev | 6 → 14 | 8 → 0 | 6 de 6 |

Se midió el selector completo, incluidas las reglas. Por ejemplo, Decider identificó la adaptación como traducción. Kev dejó dudas y la regla de evidencia insuficiente detuvo la selección. Estos casos sirvieron para ajustar las preguntas, por lo que **no estiman la precisión en canciones nuevas**.

Cada modelo recibió 41 preguntas con v5 y 37 con v6 en 14 peticiones por pasada. El ahorro del 9,8 % corresponde solo a esos controles. En el caso con varias ediciones se necesitaron 19 preguntas. El límite teórico para cuatro candidatos pasó de 17 a 26 al separar el tipo de grabación y la duración y comprobar ambos órdenes. El valor predeterminado de `--decision-questions` sigue siendo 32 por ejecución.

## Comprobaciones adicionales con v6

- **11 búsquedas guardadas, 483 candidatos.** Tres búsquedas llegaron a inferencia. Ambos selectores eligieron «De Gloria en Gloria» y «Majestuoso Poderoso». Nueve quedaron en revisión, incluida «Alza Tu Voz». Solo «De Gloria en Gloria» tenía identificadores de referencia en la captura.
- **Cinco controles de selección.** Ambos resolvieron los cinco según lo esperado. Se comprobó el conflicto de ediciones, el álbum explícito, la pista instrumental, el artista invitado y dos publicaciones con el mismo identificador de grabación. Algunos casos se resolvieron en los filtros previos.
- **40 artistas con álbum indicado.** Ambos conservaron los 40 identificadores esperados. Después del filtro quedaba un candidato por artista. Esto mide conservación de positivos conocidos.
- **Empate construido.** Dos candidatos diferían en el año y dos segundos de duración. Ambos modelos indicaron información insuficiente en las dos posiciones. Se hicieron cuatro preguntas iniciales y dos de comparación.

Ninguna selección cambió al invertir las listas. Se usaron metadatos guardados y controles construidos. No se escuchó, descargó ni sustituyó audio. No se consultó Jev.

## Reproducción

Con el servidor local del modelo elegido en ejecución, los controles independientes se pueden repetir desde la raíz del proyecto. Los puertos predeterminados son 8010 para Decider y 8009 para Kev. Se pueden cambiar con `--port`.

```powershell
.venv\Scripts\python.exe -X utf8 -m tools.benchmark_recordings decider-preguntas.json --questions --provider decider
.venv\Scripts\python.exe -X utf8 -m tools.benchmark_recordings kev-preguntas.json --questions --provider kev
.venv\Scripts\python.exe -X utf8 -m tools.benchmark_recordings kev-empate.json --tie --provider kev
.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_recording_questions.py
```

Las pruebas históricas de búsqueda y álbum requieren la captura y el catálogo locales de la [primera fase](SELECCION_V5.md). Los comandos ejecutan el código actual. Las mediciones v5 se obtuvieron con una copia anterior del selector. En el archivo de resultados, `expected_ids` vacío indica que se esperaba revisión y `null` indica ausencia de etiqueta. Las cifras resumen la pasada inicial y se guarda por separado la elección al invertir cada lista.
