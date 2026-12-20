# Revisión de las 200 solicitudes pendientes

Se añadieron 16 pistas a [song.json](../../song.json) y se mantuvieron intactas las 1.341 entradas anteriores. De las 1.553 solicitudes originales, 1.357 tienen entrada propia, 15 se han relacionado con otra fila y [181 siguen en reserva](pendientes.csv).

El [registro de las 200 decisiones](revision.csv) usa el número de fila de [la auditoría original](../auditoria.csv). Se puede filtrar por Estado y Criterio. Las referencias de una fila en reserva pueden corresponder a alternativas descartadas. Las columnas de homónimos muestran otros créditos, sin afirmar que se trate de la misma composición.

## Resultados

| Decisión | Solicitudes |
|---|---:|
| Alta por crédito, título publicado o edición identificada | 8 |
| Alta con interpretación del nombre solicitado | 8 |
| Ya representada en la lista | 3 |
| En reserva por posible confusión entre álbum y pista | 27 |
| En reserva por coincidencia con un título de otro artista de la lista | 34 |
| Edición identificada que el buscador confunde con otra | 1 |
| En reserva sin identificación concluyente | 119 |

Se consultaron metadatos de vídeos de YouTube Music para las 200 solicitudes y se buscaron coincidencias en catálogos como Spotify, Amazon Music, Apple Music, TIDAL e Invubu. El cruce de Deezer abarcó 488 publicaciones con 5.141 entradas de pista, incluidas reediciones. Se consultaron créditos adicionales de 161 pistas y se hicieron búsquedas de letras y acordes para 140 solicitudes. La cobertura varía por artista. No encontrar una publicación no demuestra que la canción no exista.

## Decisiones que requieren contexto

- En el álbum [Muéstrame Tu Gloria](https://www.deezer.com/album/175921), la pista homónima es de [Yvonne Muñoz](https://music.apple.com/us/song/206308830). Danilo Montero canta «Abre Mis Ojos», que ya estaba en la lista. La solicitud independiente a nombre de Danilo sigue en reserva.
- El [Instituto CanZion](https://www.institutocanzion.com/musica-y-acordes/marco-barrientos/descansa-en-mi) permite relacionar «Yo Soy Tu Paz» con «Descansa en Mí». La pista del álbum está acreditada a [Eddie Coronado](https://music.apple.com/us/song/206610416).
- Las filas 777, 784, 785, 786, 788, 848, 1035 y 1071 se interpretaron a partir de títulos, discos o frases. Se verificaron las publicaciones propuestas, aunque la intención original admite otras lecturas. En «Te Amo», la prueba priorizó la edición de *Íntimo* sobre la de *Yo Soy Tu Padre*. En «A Tus Pies» se eligió [Estar a Tus Pies](https://www.youtube.com/watch?v=Nh_GodxAnRs) por la frase exacta. También existe «A Sus Pies».
- Se mantuvieron explícitos el [remix de Marky con Marcos Yaroide](https://www.youtube.com/watch?v=0l8tIa-IrQw) y la [pieza instrumental de Ingrid Rosario](https://www.deezer.com/track/10874332). Son las ediciones identificadas con esos créditos.
- «Siguiendo La Nube» y «No Hay Nadie Como Tú» se interpretaron como referencias a las pistas existentes de [Vino Nuevo](https://www.musica.com/letras.asp?letra=1403824) y [Generación 12](https://generacion12.net/acordes-y-letras/no-hay-otro-dios/). El sencillo de [Miel San Marcos con Barak](https://music.apple.com/us/album/nadie-como-t%C3%BA-single/1536980045) ya figuraba en la lista.

## Pruebas de recuperación

En 13 altas, la consulta de YouTube Music por artista y título con el clasificador heurístico del proyecto devolvió una publicación compatible en primer lugar. Para «Tu Amor No Tiene Fin» se necesitó incluir el álbum [Mi Casa Te Servirá](https://www.deezer.com/track/4366731411) en la prueba. El JSON solo guarda artista y título. Para «Espíritu Santo» se recuperó el [vídeo de Misael Valera con Marcos Brunet](https://www.youtube.com/watch?v=uNB7vZeCpAg) mediante la búsqueda de YouTube.

La pista [Sea La Luz](https://generacion12.net/seamos-luz/sea-la-luz/) de Generación 12 se comprobó en el [álbum de YouTube Music](https://www.youtube.com/watch?v=7NYok1YkGJg). Dura 59 segundos. La consulta por nombre priorizó un vídeo de terceros.

La fila 950 quedó fuera. [Marcos Yaroide 25 (La Trayectoria)](https://music.amazon.com/tracks/B0H8P5K4W7) incluye una edición de «Que se abran los cielos» de 3:30. La búsqueda recuperó [15 Años Después](https://www.youtube.com/watch?v=xehL7gIPv3Y). Se conservó la entrada general anterior.

La revisión posterior confirmó el ISRC `QZ2J21507489`, la duración de 3:30 y el sello Zarza Music mediante [Deezer](https://www.deezer.com/track/4150636762), [Apple Music](https://music.apple.com/us/album/que-se-abran-los-cielos/6790351029?i=6790351421) y [SoundCloud](https://soundcloud.com/marcosyaroide/que-se-abran-los-cielos). El ID de SoundCloud es `2388102651`. La publicación expone una muestra de 30 segundos. El reproductor enlazado desde [Online Radio Box](https://onlineradiobox.com/track/1242595906256933979/) apunta al [videoclip de 4:02](https://www.youtube.com/watch?v=irVXapVgYp8). El [acústico](https://www.youtube.com/watch?v=jlERRO5H074) se publicó en 2018 y la [interpretación de 2024](https://www.youtube.com/watch?v=Z8igDXpJx4Y) se describe como una toma en vivo en el ministerio Cielos Abiertos. La pista de *La Trayectoria* sigue sin un ID de YouTube confirmado para incorporarla a la lista.

En el seguimiento se compararon las muestras públicas del catálogo con fragmentos del acústico de 2018 y de la toma en vivo de 2024. La comparación no confirmó ninguna de las dos como el audio del álbum. La edición de 25 años sigue pendiente de una prueba de descarga completa.

El cruce entre plataformas recuperó la pista 4 en [Spotify](https://open.spotify.com/track/1q2yO7LDBkvH5A7wN5CVtE) y [TIDAL](https://tidal.com/track/345898538). Los metadatos públicos de TIDAL y el registro de [Songlink](https://song.link/s/1q2yO7LDBkvH5A7wN5CVtE) coinciden en el ISRC `QZ2J21507489`. [Qobuz](https://www.qobuz.com/be-nl/album/marcos-yaroide-25-la-trayectoria-marcos-yaroide/y0wzbjcsb2y2o) ofrece comprar y descargar la pista 4 de 3:30.

Se ejecutaron dos intentos en una carpeta temporal con el rango de 200 a 220 segundos. El comando por URL rechazó la muestra de SoundCloud por su duración de 30 segundos. El comando por lista y álbum descartó las otras versiones. Ambos intentos terminaron sin generar un archivo de audio. La pista de 25 años queda en reserva hasta disponer del archivo completo o de una fuente compatible con el descargador.

La biblioteca ya contiene un archivo titulado «Que Se Abran Los Cielos (25 años)». Sus metadatos y el historial señalan [la publicación de Iglesia Shekinah](https://soundcloud.com/iglesia-shekinah/marcos-yaroide-que-se-abran), ID `158814098`, de 4:05. El audio local duró 245,16 segundos y sus huellas no coincidieron con las muestras de Apple Music y SoundCloud de la edición de 2024. El archivo se conservó para revisión.

Las pruebas de recuperación de la revisión de 200 solicitudes se hicieron con metadatos, sin modelos de decisión ni selecciones manuales.
