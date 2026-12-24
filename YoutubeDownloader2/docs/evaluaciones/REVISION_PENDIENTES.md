# Revisión de las siete canciones pendientes

12 de diciembre de 2026 · [Lista original](../../song.json) · [Siete peticiones](../../tests/pending_songs.json) · [Cinco consultas alternativas](../../tests/alternate_titles.json)

Las siete peticiones siguen sin una pista independiente confirmada con el título y el intérprete de la lista. **Dos posibles duplicados ya tienen una grabación de otro artista en la misma lista.** Una tercera petición tiene una alternativa de dos artistas que también aparecen en ella. No he cambiado los títulos ni los archivos de audio.

## Qué haría con cada entrada

| Petición | Evidencia y recomendación |
|---|---|
| Juan Carlos Alvarado · El Shaddai | El ID del historial coincide con [el video oficial de El Shaddai, Mi capitán (Medley)](https://www.youtube.com/watch?v=kEh5zoy6I-k) de *Esencia*. La grabación sí corresponde al artista. Si se buscaba el popurrí, conservarla y usar el título completo. La pista independiente de [Danny Berríos](https://music.apple.com/us/song/1776845299) ya está en la lista. [Marcos Yaroide](https://www.youtube.com/watch?v=CAi_H8Mc6zc) también tiene un título igual. |
| Juan Carlos Alvarado · Fuego | [Fuego (En Vivo)](https://music.apple.com/us/album/fuego-en-vivo/1580194815) es un álbum. Ninguna de las 25 pistas consultadas lleva ese título por sí solo. [Fuego de René González](https://www.youtube.com/watch?v=ua4Q3kg40d8) ya está en la lista, al igual que «Aviva El Fuego» de Alvarado. Otra posibilidad del mismo artista es [El Fuego En El Altar](https://music.apple.com/us/song/6799264368). Marcar como posible duplicado. |
| José Luis Reyes · Cuán Grande | La coincidencia exacta de dos artistas de la lista es [Ingrid Rosario con Danilo Montero](https://music.apple.com/us/song/1744036961). Hay [un video de un tercero](https://www.youtube.com/watch?v=Ps_xT5oVUFs) que menciona a Reyes y Rafael Montalvo en «Cuán grande es Él». Reyes también tiene [Eres Grande](https://music.apple.com/us/album/eres-grande/522955396?i=522956072). Escuchar antes de reasignar. |
| José Luis Reyes · Alza Tu Voz | [Alza Tus Ojos](https://music.apple.com/us/album/alza-tus-ojos/619381470?i=619381580) ya figura por separado. [Forgiven](https://www.youtube.com/watch?v=IBbGBNKCoWQ) tiene «Alza Tu Voz», pero una coincidencia de título por sí sola resulta insuficiente. |
| José Luis Reyes · Solo Dios | No pude atribuir la petición a Reyes. «El Dios de lo Imposible» ya tiene su propia entrada. Hay varios homónimos, entre ellos [Liberty Worship Collective y LWC Español](https://music.apple.com/us/album/solo-dios-single/1839685780). Dejar pendiente. |
| José Luis Reyes · Mi Esperanza | El video histórico [acredita a José Luis Destine](https://www.youtube.com/watch?v=9p0u5N7mtEU). No encontré una publicación equivalente de Reyes ni una atribución convincente entre los artistas de la lista. Dejar pendiente. |
| Juan Carlos Alvarado · Mi Todo Eres Tú | La descarga histórica tenía otro título. Hay [una canción de Dariana De León con Ander Bock](https://www.darianadeleon.com/canciones/mi-todo-eres-tu/) con ese nombre. No hay evidencia suficiente para seleccionarla. Dejar pendiente. |

## Cómo se comprobó

- Revisé 130 pistas en 25 lanzamientos del perfil de José Luis Reyes y 234 pistas en 23 lanzamientos del de Juan Carlos Alvarado en YouTube Music. De las 234, solo 155 tenían a Alvarado en el primer crédito con su ID. También consulté 215 pistas de Palabra en Acción, con lanzamientos compartidos. Los recuentos incluyen reediciones.
- Contrasté los resultados con iTunes, que devolvió 125 entradas para [Reyes](https://music.apple.com/us/artist/jos%C3%A9-luis-reyes/263611312) y 200 para [Alvarado](https://music.apple.com/us/artist/juan-carlos-alvarado/15621947). Estos catálogos pueden omitir publicaciones regionales, material antiguo y actuaciones en directo.
- La simulación de las siete consultas con búsqueda ampliada detectó un álbum, un popurrí y cinco títulos sin pista coincidente. Las cinco consultas alternativas devolvieron coincidencias del artista y título propuestos. Dos ya estaban en la lista. Son pruebas de recuperación por metadatos, sin validación auditiva.
- Pasaron 825 pruebas automatizadas, incluidas 16 nuevas. Se probó la recuperación con búsquedas ordinarias vacías, créditos ambiguos, pistas instrumentales, consultas simultáneas, caché, fallos parciales y títulos compartidos por varios artistas.

## Repetir sin descargar

Desde la raíz en PowerShell, con el entorno del proyecto activo.

```powershell
ytdl --dry-run --sources youtube --deep-search --file tests/pending_songs.json
python -X utf8 -m tools.review_titles tests/pending_songs.json --playlist song.json --hint "musica cristiana" --hint "alabanza" --hint "adoracion"
ytdl --dry-run --sources youtube --file tests/alternate_titles.json
```

La primera orden consulta hasta 40 lanzamientos por artista cuando falla la coincidencia habitual. Reutiliza las discografías completas durante 30 días. La segunda comprueba si el mismo título está en la lista con otro artista y busca créditos con esos títulos sin exigir el intérprete original. Solo muestra sugerencias de artistas ya presentes en la lista. Las sugerencias no intervienen en la selección automática. La tercera permite probar otras búsquedas sin editar `song.json`.
