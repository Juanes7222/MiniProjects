# Auditoría de song.json

## Lista consolidada

La lista para descargar es [song.json](../song.json). Contiene **1.357 canciones** en 74 grupos de artista o colaboración. La [revisión de las 200 pendientes](revision200/INFORME.md) incorporó 16 canciones, vinculó 3 con pistas ya presentes y dejó [181 en reserva](revision200/pendientes.csv). La [revisión de 193 solicitudes](titulos193/INFORME.md) documenta la fase previa. Las listas, el índice y los recuentos de las fases anteriores son históricos. Los números de fila remiten a [la auditoría original](auditoria.csv).

## Actualización del 14 de diciembre de 2026

La [fase 8](fase8/INFORME.md) revisó las 230 pendientes con Decider y Kev locales. Se incorporaron **12 canciones**. La [selección de la fase 8](song.verificado.json) tenía **1.325 canciones**, [218 pendientes](pendientes.csv) y 10 copias o secciones agrupadas. En el [buscador](index.html) usa «Fase 8» para consultar las decisiones de esa fase y sus fuentes.

Las cifras siguientes documentan la segunda revisión y se conservan como punto de comparación.

## Segunda revisión

12 de diciembre de 2026 · [Explorar las canciones](index.html) · [Ver las 378 decisiones](revision_378.csv) · [Pendientes](pendientes.csv) · [Todas las filas](auditoria.csv) · [Repeticiones y agrupaciones](duplicados.csv)

La [lista verificada](song.verificado.json) pasa de **1.168 a 1.313 canciones**. Conserva todas las entradas anteriores e incorpora 145. El archivo de origen tenía 1.553 solicitudes de 38 artistas. La selección resultante tiene 62 claves de artista porque algunas grabaciones se publicaron bajo el nombre de un colaborador o de otra formación.

| Destino de las 378 solicitudes | Filas |
|---|---:|
| Incorporadas con el nombre solicitado | 84 |
| Incorporadas con el título o el crédito corregido | 61 |
| Integradas en otras pistas de la selección | 3 |
| Pendientes de identificar | 230 |

La [lista amplia](song.sin_duplicados.json) contiene 1.543 entradas, incluidas las 230 pendientes. Se descontaron las siete copias de la primera revisión y tres secciones de pistas agrupadas. Las dos listas conservan la corrección inicial de Paola a [Pahola Marino](https://music.apple.com/us/song/313138657) en sus 40 canciones.

## Cómo comprobar los resultados

En el [buscador](index.html), el filtro **Nuevas** muestra las 145 incorporaciones y **Segunda revisión** recupera las 378 solicitudes. El número identifica la posición original, empezando por 1. El [CSV de esta revisión](revision_378.csv) conserva el estado inicial, el texto solicitado, el resultado, el artista y el título seleccionados, las relaciones entre filas y hasta tres enlaces. Una entrada pendiente tiene las columnas de selección vacías. Los enlaces de esas filas pueden mostrar una alternativa descartada.

Cada una de las 145 incorporaciones tiene al menos dos referencias. Algunas plataformas comparten los datos del mismo distribuidor. Las categorías de la tabla indican el criterio principal utilizado para cada decisión.

| Criterio | Nuevas | Alcance |
|---|---:|---|
| Catálogo o publicación | 73 | Títulos, invitados, erratas y pistas identificados en publicaciones o créditos. |
| Índices de álbum | 24 | Lista de pistas de Los Clarines del Rey en Online Radio Box, cotejada con Invubu en 23 casos y con un video en la fila 1398. |
| Crédito compartido | 23 | Coincidencia con el crédito del artista solicitado en una publicación conjunta. |
| Interpretación del título | 17 | La publicación existe. Se infirió qué pista se buscaba a partir de una abreviación, errata o nombre de álbum. |
| Fuentes secundarias | 8 | Discografías, reseñas y videos de terceros. Filas 593, 594, 596, 599, 1369, 1370, 1372 y 1375. |

**Conviene escuchar primero las 17 interpretaciones del título y las 8 basadas en fuentes secundarias.** Para verlas, activa «Nuevas» y escribe «Interpretación del título» o «Fuentes secundarias». La existencia de una grabación no garantiza que sea la edición que se quiso pedir. El JSON contiene búsquedas por nombre. Los enlaces del informe sirven para comprobar la selección si el descargador devuelve otra versión.

## Cambios que explican el resultado

- En 28 filas se cambió la clave de artista. En 26 se eligió un crédito compartido y en dos se precisó el nombre de Dúo Hermanos Devia. El primer artista encabeza la búsqueda y la notación «feat.» conserva al participante solicitado, incluso cuando una plataforma los presenta como coartistas. El campo de crédito muestra los nombres encontrados. Por ejemplo, [Dulce Espíritu / En Honor a Ti](https://www.youtube.com/watch?v=G9idVX7QqJg) reúne a Misael Valera, Lid Galmes y Marcos Brunet. [Tu Presencia](https://www.deezer.com/track/124768328) corresponde a Yamilka con Barak.
- En la fila 1535, «Ya Basta De Pescar» pasa a [Ya Basta de Pecar](https://music.apple.com/us/album/ya-basta-de-pecar/6799301539?i=6799301891). En la 1250, «Atrápame a Ti» pasa a [Atráeme a Ti](https://www.youtube.com/watch?v=VIx-RDz26VA). Las filas 1030 y 1031 corrigen los nombres de Jorge Szczecko y Sarai Carrevedo.
- Los Clarines del Rey recupera 52 de sus 63 solicitudes. Cuarenta y ocho títulos coinciden con los índices de los volúmenes, incluidos 24 con enlace a Spotify, como [El Barco de Salvación](https://open.spotify.com/track/4c5BnXDnU9kKxX3XIuUeUo). Cuatro tienen respaldo secundario. Quedan 11 pendientes.
- En el álbum [Entraré a Jerusalén](https://open.spotify.com/album/67ItS2EViCT6fYNCAO7Fdw) de René González, las pistas [3](https://open.spotify.com/track/3yuTUoL98HfA9D7XvXvSTS) y [15](https://open.spotify.com/track/5vbDBKDDCcHHJ2wZOqzVSw) comparten parte del título, pero duran 3:22 y 4:18. Se conservaron las dos.
- La fila 386, [De Gloria En Gloria de Marcos Witt](https://www.youtube.com/watch?v=E_ryat31qT8), sigue en la selección anterior. Esta revisión no modificó los archivos de audio.

## Pistas agrupadas en la segunda revisión

| Conservada | Integradas | Motivo |
|---:|---|---|
| 314 | 315 y 316 | «Qué Bueno Es Alabarte», «Cantan Los Pajarillos» y «Oh Fuego Ven» corresponden a [Cumbia Celestial](https://www.youtube.com/watch?v=5hgNHyecNvA) de Los Hijos del Rey. El [índice de Simplemente Éxitos](https://www.youtube.com/watch?v=p77m1rHSpi4&t=897s) sitúa las secciones en 14:57, 17:18 y 18:03. |
| 501 | 502 | «Has Ganado La Victoria» y «Tu Nombre Levantad» forman la pista 2 de [Él Vive](https://musicbase.net/el-vive) de Miguel Cassina. Ambas búsquedas devolvieron el mismo identificador de grabación, USV291436902. |

## Qué sigue pendiente

| Motivo | Filas |
|---|---:|
| Sin confirmación suficiente | 107 |
| Mismo nombre bajo otro crédito | 65 |
| Posible nombre de álbum | 32 |
| Indicios de terceros o perfiles sin identificar | 13 |
| Dudas de título | 6 |
| Dudas de versión | 6 |
| Colaboración con identidad ambigua | 1 |

No se sustituyó un intérprete por otro basándose solo en un título compartido. Por ejemplo, [Bajo Tu Nube](https://www.ricardoquinteros.com/diosasombroso/tienda/bajo-tu-nube.html) está documentado como disco. La pista de Juan Carlos Alvarado que incluye [El Shaddai](https://www.youtube.com/watch?v=kEh5zoy6I-k) también incluye «Mi Capitán». Para «Cristo Eres Bello» de Marcos Witt se encontraron [ediciones instrumentales](https://www.deezer.com/track/108625622). Una búsqueda sin coincidencias no demuestra que la obra no exista.

## Repeticiones de la primera revisión

En el archivo original no se repite literalmente ninguna pareja de artista y título, ni después de normalizar mayúsculas, acentos y puntuación. **116 títulos normalizados** se repiten en más de una entrada. Al separar también el crédito de invitado son 123 grupos. Compartir un título por sí solo no justifica borrar una interpretación.

Las siete decisiones siguientes son reversibles. La columna «Omitida» indica la fila que se quitó de las dos copias. Los números se pueden buscar en el [informe interactivo](index.html).

| Conservada | Omitida | Publicación | Evidencia |
|---:|---:|---|---|
| 746 | 869 | [Lo Único Que Quiero](https://www.youtube.com/watch?v=WScRohDNdfQ) | Marco Barrientos y Marcela Gándara, con los créditos invertidos. |
| 758 | 1048 | [Digno](https://www.youtube.com/watch?v=AmMyDkbKA1Q) | Marco Barrientos y Marcos Brunet, con los créditos invertidos. |
| 799 | 860 | [Dame Tus Ojos](https://music.apple.com/us/song/205617442) | Jesús Adrián Romero y Marcela Gándara, con los créditos invertidos. |
| 903 | 1102 | [¿A Quién Iré?](https://www.youtube.com/watch?v=3hIxomTK2jA) | Jaime Murrell e Ingrid Rosario, con los créditos invertidos. |
| 1256 | 1290 | [Todo Va Estar Bien](https://music.apple.com/us/song/1734838456) | Barak. La fila omitida intercala una «a» adicional. |
| 1187 | 1043 | [Creo en Ti](https://www.youtube.com/watch?v=0HoQp84Bf68) | Probable. Ambas búsquedas apuntan a la colaboración de Julio Melgar y Marcos Brunet. Hay otras ediciones, incluida [una en vivo de Melgar](https://www.youtube.com/watch?v=IMJhRLI9_Sk). |
| 396 | 1122 | [Somos el pueblo de Dios](https://www.youtube.com/watch?v=NXMuFZ0g5B0) | Probable. [Apple](https://music.apple.com/us/album/somos-el-pueblo-de-dios/17305430?i=17305401) y YouTube Music muestran los mismos cuatro intérpretes de *Homenaje a Jesús* en distinto orden. Se retuvo la primera petición. |

Se mantuvieron las dos solicitudes de «Está Cayendo» de José Luis Reyes porque una especifica el directo de Colombia. Para «Que Se Abran los Cielos» de Marcos Yaroide, la copia amplia conserva la petición «25 años» hasta identificar esa edición. Tampoco se combinaron los distintos intérpretes de «Creo en Ti» que tienen otras grabaciones propias.

## Recuento por artista solicitado

La columna «Nuevas» forma parte de «En selección». Cada fila se cuenta una sola vez según el artista de entrada, incluso si su crédito cambió.

| Artista | Total | En selección | Nuevas | Pendientes | Omitidas |
|---|---:|---:|---:|---:|---:|
| Abel Zavala | 43 | 42 | 1 | 1 | 0 |
| Abraham Zelada | 35 | 35 | 1 | 0 | 0 |
| Alejandro Alonso | 51 | 51 | 0 | 0 | 0 |
| Benjamín Rivera | 34 | 34 | 2 | 0 | 0 |
| Danny Berríos | 60 | 60 | 1 | 0 | 0 |
| Jorge Lozano | 23 | 23 | 1 | 0 | 0 |
| Jose Luis Reyes | 28 | 16 | 1 | 12 | 0 |
| Juan Carlos Alvarado | 36 | 25 | 1 | 11 | 0 |
| Los Hijos Del Rey | 31 | 29 | 5 | 0 | 2 |
| Manuel Bonilla | 26 | 25 | 1 | 1 | 0 |
| Marcos Witt | 126 | 119 | 3 | 7 | 0 |
| Miguel Cassina | 36 | 33 | 10 | 2 | 1 |
| Oscar Ruíz | 23 | 21 | 2 | 2 | 0 |
| Paola Marino | 40 | 40 | 0 | 0 | 0 |
| René González | 47 | 45 | 11 | 2 | 0 |
| Ricardo Quinteros | 24 | 5 | 1 | 19 | 0 |
| Ricardo Rodríguez | 21 | 6 | 2 | 15 | 0 |
| Vicente Montaño | 34 | 34 | 9 | 0 | 0 |
| Vino Nuevo | 24 | 16 | 0 | 8 | 0 |
| Marco Barrientos | 53 | 37 | 6 | 16 | 0 |
| Jesús Adrián Romero | 53 | 51 | 1 | 2 | 0 |
| Marcela Gándara | 27 | 10 | 1 | 15 | 2 |
| Jaime Murrell | 46 | 42 | 0 | 4 | 0 |
| Marcos Yaroide | 36 | 24 | 6 | 12 | 0 |
| Renan Carias | 43 | 43 | 1 | 0 | 0 |
| Melissa Quiles | 15 | 14 | 0 | 1 | 0 |
| Marcos Brunet | 35 | 22 | 6 | 11 | 2 |
| Roberto Orellana | 22 | 9 | 0 | 13 | 0 |
| Ingrid Rosario | 30 | 28 | 0 | 1 | 1 |
| Danilo Montero | 58 | 32 | 4 | 25 | 1 |
| César Dario | 26 | 20 | 0 | 6 | 0 |
| Julio Melgar | 47 | 46 | 2 | 1 | 0 |
| Dahaira | 19 | 18 | 2 | 1 | 0 |
| Barak | 50 | 36 | 4 | 13 | 1 |
| Stanislao Marino | 63 | 63 | 4 | 0 | 0 |
| Los Clarines del Rey | 63 | 52 | 52 | 11 | 0 |
| Generación 12 | 74 | 57 | 2 | 17 | 0 |
| Hermanos Devia | 51 | 50 | 2 | 1 | 0 |
| **Total** | **1.553** | **1.313** | **145** | **230** | **10** |

## Método y límites

La primera revisión examinó 1.196 lanzamientos de YouTube Music, 61 respuestas de perfiles de iTunes, búsquedas de canciones y videos, páginas de artistas y fuentes secundarias. La segunda añadió una consulta en Deezer para cada una de las 378 pendientes, con hasta 30 resultados por consulta. En 132 no hubo resultados. La última columna del CSV registra el número de candidatos devueltos, incluidos los que no correspondían a la petición.

Según el caso, se contrastaron colaboradores, identificadores, títulos, duraciones, álbumes y versiones con Spotify, Apple Music, canales de artistas y discografías. Se compararon las entradas por artista y título normalizados, se revisaron enlaces compartidos y se conservaron títulos homónimos de intérpretes distintos. Esta revisión comprueba metadatos. No identifica voces ni demuestra la primera grabación histórica de cada composición. Los resultados y la disponibilidad pueden variar por región.

El informe interactivo funciona sin conexión salvo al abrir enlaces externos. Los CSV usan UTF-8 y punto y coma como separador. El archivo song.json permaneció intacto. Su huella SHA-256 es `24bb67a71560b4a2a852b1280867836d129136943d494e2dff8e2f59fa0773aa`.
