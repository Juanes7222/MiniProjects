# Panel de terminal

Ejecuta **`ytdl`** o `python -m ytdl_core` para abrir la pantalla de inicio.
En una terminal interactiva, las operaciones compatibles abren el panel por
defecto. Si indicas un comando, se inicia directamente la operación elegida.

La instalación normal con `python -m pip install -e .` incluye el panel.
Para consultar la actividad de una GPU NVIDIA instala `python -m pip install -e ".[tui]"`.
Se requiere FFmpeg para procesar audio y `ffplay` para escuchar fragmentos.

![Pantalla de inicio del descargador](inicio.png)

Elige la operación, la lista JSON y la carpeta de la biblioteca. Puedes dejar
la lista vacía para revisar toda la biblioteca. Al descargar, elige entre la
heurística y los motores locales Decider o Kev. Configura el formato, la tasa
de audio o altura de video y el número de trabajadores. El botón de inicio indica la operación que vas a ejecutar.
**Explorar** abre un selector de archivos o carpetas. Arriba aparecen las cinco
listas recientes. **Retroceso** sube al directorio padre. En el selector de
carpetas, **Ctrl+Intro** elige la carpeta abierta. El formulario muestra
el tamaño de la lista y solo valida los campos aplicables a la operación.
**Ctrl+Intro** ejecuta la operación seleccionada.
La pantalla inicia en revisión para evitar descargas accidentales. También
puedes saltar el formulario con los comandos que aparecen más abajo.

### Preparar una descarga

En **Descargar**, la vista previa indica cuántas canciones tiene la lista,
cuántas fallaron antes en la biblioteca elegida y cuántas entrarán en el lote.
**Ya guardadas** viene configurado para omitir los archivos existentes
(`--skip-existing`). Estos archivos entran en el lote para comprobarlos.
Si quieres volver a procesarlos, cambia esa opción al iniciar la sesión.

| Fallos previos | Qué entra en el lote |
| --- | --- |
| Reintentar (predeterminado) | Toda la lista, incluidas las fallidas |
| Omitir | Las canciones de la lista que no tienen un fallo pendiente |
| Solo fallidas de esta lista | Únicamente las fallidas incluidas en el JSON |
| Reintentar según motivo | Las canciones sin fallo pendiente y las fallidas por los motivos que marques |

En **Motivos**, usa las flechas para moverte, **Espacio** para marcar o
desmarcar cada motivo, **Intro** para aplicar y **Esc** para cancelar.
Para añadir canciones sin repetir fallos anteriores, deja **Ya guardadas**
en **Omitir archivos válidos** y elige **Omitir** en **Fallos previos**.
Las fallidas excluidas conservan sus intentos y quedan fuera de la reanudación.
La operación independiente de reintentos utiliza toda la cola de la biblioteca.

Con Decider o Kev, antes de abrir el panel verás el nombre del motor, la
etapa de inicio y el tiempo transcurrido. La primera carga puede tardar
varios minutos. El indicador se mueve mientras se espera al servidor local.
No se muestra la animación con `--quiet` ni al redirigir la salida.

![Panel de terminal con la búsqueda de De Gloria en Gloria](terminal.png)

La captura muestra una simulación con once conjuntos de candidatos guardados. El
inspector indica qué grabación propuso la heurística. El resultado puede variar
cuando cambian las fuentes.

## Elige cómo empezar

Los comandos usan el directorio de salida habitual. Si tu biblioteca está en otro
lugar, añade `--output "ruta"` en cada ejecución.

| Objetivo | Comando |
| --- | --- |
| Consultar los comandos | `ytdl help` |
| Ver un ejemplo y las opciones de descarga | `ytdl download --help` |
| Ver las opciones agrupadas y la versión | `ytdl --help` y `ytdl --version` |
| Revisar toda la biblioteca | `ytdl review` |
| Revisar alertas y fallos de una lista | `ytdl review song.json --review-scope partial` |
| Revisar toda la lista, incluidas las verificadas | `ytdl review song.json --review-scope full` |
| Priorizar conflictos de una lista | `ytdl review song.json --active-review` |
| Buscar sin descargar audio ni iniciar modelos | `ytdl search song.json` |
| Verificar archivos y generar informes | `ytdl verify song.json --report json --report csv` |
| Iniciar descargas con Decider local | `ytdl download song.json --decider --skip-existing` |
| Procesar fallos previos con Kev local | `ytdl retry --kev --skip-existing` |
| Reanudar un lote interrumpido | `ytdl resume --output ./downloads` |
| Auditar el estado de la biblioteca | `ytdl audit --output ./downloads` |
| Consultar tiempos históricos | `ytdl performance --output ./downloads` |
| Comparar dos archivos locales | `ytdl compare pista.mp3 referencia.flac` |
| Descargar una URL en modo lineal | `ytdl url "URL" --limit 1` |
| Verificar y volver a descargar archivos dañados o ausentes | `ytdl repair song.json` |

### Elegir una grabación en la lista

Cada artista admite títulos de texto y objetos con un campo `title`. Los otros campos son opcionales.

```json
{
  "Marcos Witt": [
    "Tu Fidelidad",
    {
      "title": "De Gloria En Gloria",
      "album": "Tú y Yo (En Vivo)",
      "edition": "En vivo en español",
      "youtube_id": "E_ryat31qT8"
    }
  ]
}
```

- `album` exige que coincida el nombre del álbum en los metadatos, con tolerancia a mayúsculas y tildes.
- `edition` exige que la descripción de la edición figure en el título o en el álbum. Por ejemplo, `"En vivo"` admite también `"Live"`.
- `youtube_id` fija el vídeo de 11 caracteres. Cuando está presente, el álbum y la edición documentan ese vídeo. Si está rechazado, no se puede consultar o falla la descarga, no hay sustitución automática por otro vídeo. Los límites de duración indicados en el comando se siguen aplicando.

Los criterios de la lista prevalecen sobre las preferencias previas. Los rechazos guardados siguen vigentes. `--skip-existing` comprueba los datos registrados antes de omitir una pista con criterios de grabación. Estos campos se guardan también al reanudar un lote o reintentar un fallo y se conservan con `--update-json`.

**Reparar puede eliminar archivos que fallen la verificación.** Para ver primero
el diagnóstico, usa `verify`. La opción `--update-json` reemplaza el archivo de
entrada con estados por canción. Para obtener informes separados, usa `--report`.

La sintaxis clásica sigue disponible. Por ejemplo, `ytdl --file song.json --dry-run`
equivale a `ytdl search song.json`. Coloca el archivo justo después del comando
o usa `--file RUTA`. También puedes usar `--data` con JSON o `--profile NOMBRE`.
Los tiempos de espera, las fuentes y el número de trabajadores se validan
después de combinar el perfil con las opciones explícitas.

El lote **empieza al abrir el panel** salvo en revisión. Las solicitudes idénticas
de un mismo artista se procesan una vez. La simulación consulta las fuentes y
puede actualizar la caché y el historial local. La descarga usa el motor habitual.
Puedes añadir `--decider` o `--kev` para usar el proveedor local que tengas configurado.

## Pendientes de la auditoría

Pulsa **6** o abre **Solicitudes** en la barra superior para revisar las 181
solicitudes [en reserva](../auditoria_song/revision200/pendientes.csv). Filtra
por motivo o estado y usa las flechas para cambiar de fila. El detalle muestra
la explicación de la auditoría y las referencias disponibles.

Pulsa **/** para buscar por título o artista, **F** para alternar las filas sin
revisar y **C** para copiar las referencias en terminales compatibles con OSC 52.
**Intro** abre el editor. **I**, **L**, **X** y **S** abren el editor con el
estado identificado, en lista, descartado o aplazado, respectivamente.
**Ctrl+Intro** guarda y avanza a la próxima fila. **Ctrl+S** guarda y
conserva la posición. Las notas se conservan incluso en **Sin revisar**.
El editor avisa de duplicados y **E Exportar** indica cuántas altas nuevas hay.
El signo de interrogación indica que la lista base no se pudo leer.

En el editor puedes guardar la resolución. Puedes marcarla como
identificada, ya en la lista, descartada o aplazada. En los dos primeros casos,
anota qué pista corresponde a la solicitud. Para reabrirla, elige **Sin revisar**
y guarda. Las decisiones se registran en el historial de
la biblioteca elegida (`.ytdl-history.sqlite3`). Al abrir la bandeja de nuevo en
esa biblioteca se recuperan los filtros y la última fila seleccionada.

Para preparar cambios a la lista, revisa el artista y el título al marcar una
canción como **Identificada**. Las identificaciones guardadas antes de añadir
esos campos toman el artista y el título de la solicitud hasta que los edites.
Pulsa **E Exportar** para abrir la vista previa de las altas
identificadas de toda la bandeja. Las pestañas **Se añadirán** y **Duplicadas**
muestran las canciones de cada grupo. Para las duplicadas, el panel indica si
ya figuran en la lista base o se repiten dentro de la propuesta.

Pulsa **Intro** en la vista previa para guardar `song.propuesta-*.json` en la
carpeta de la biblioteca. Puedes abrir ese archivo como cualquier lista del
panel. **Esc** vuelve a la bandeja sin exportar y `song.json` se conserva.

## Trabajos en paralelo

![Trabajos simultáneos y detalle de una descarga con datos simulados](workers.svg)

La captura corresponde a un ensayo con datos simulados. Durante una descarga,
pulsa **W** para ver las canciones en curso sin recorrer toda la lista. Pulsa
de nuevo para localizar esperas, reintentos y trabajos sin avance. Las dos
pulsaciones siguientes muestran fallos y la cola completa. **Intro** mantiene
abierta la ficha aunque la canción deje de cumplir el filtro. **Esc** vuelve
a la lista. Puedes combinar estas vistas con la búsqueda por texto.

- **Ocupación.** En una pantalla de al menos 110 columnas y 31 filas,
  cada barra muestra los trabajos asignados y el límite actual. Si ves
  `3/4 de 8`, hay tres trabajos en una etapa que admite cuatro de los ocho
  configurados. Una reducción deja terminar los que ya estaban dentro. Los
  reintentos pueden retener una plaza durante la espera. El total en curso
  excluye estas esperas. La IA usa plazas de búsqueda.
- **Cola.** En la primera etapa incluye las canciones pendientes de admisión.
  En las demás cuenta las que esperan pasar de etapa o recibir recursos.
  El tiempo a la derecha es la media de procesamiento de la etapa. En las
  ventanas más anchas, `+` indica la espera media tras la etapa anterior.
- **Alertas.** Una etapa llena con cola durante cinco segundos aparece al
  límite. Una canción sin cambios durante 30 segundos aparece en la vista
  de esperas. Una inferencia larga puede provocar este aviso sin haberse
  detenido. Los reintentos por HTTP 429 y la reducción de capacidad por
  presión de CPU, RAM o VRAM se indican por separado.
- **Velocidad y tiempo restante.** La velocidad deja de sumarse al entrar
  en espera o si pasan cuatro segundos sin progreso. Sin tamaño conocido
  se muestran los bytes recibidos. La estimación del lote usa hasta 60
  segundos de actividad reciente, excluye las pausas de entrada y requiere
  al menos tres segundos y dos resultados recientes.
- **Pantallas pequeñas.** El panel resume los grupos con Bús, Ver, Des y
  Pos. Pulsa **Intro** para ver el detalle de una canción. **Z** deja más
  espacio a la tabla. En ráfagas de eventos el registro visible prioriza
  avisos y las últimas líneas. La ficha conserva la cronología reciente.

Para probar el panel con ocho trabajadores de búsqueda y descarga, ejecuta
`ytdl download song.json --workers 8 --skip-existing`. El comando inicia
descargas. Para elegir cada grupo usa, por ejemplo, `--stage-workers 8 3 6 2`
en el orden búsqueda, verificación, descarga y posproceso. La verificación de
biblioteca utiliza un grupo propio. La simulación con `--dry-run` sigue siendo
secuencial. La [prueba de carga sin red](evaluaciones/FASE11.md) reproduce las cuatro
etapas en un directorio temporal.

## Qué ocurre cuando el modelo duda

Si dos finalistas superan las verificaciones individuales y el modelo se
abstiene de elegir, el descargador contrasta los créditos, el álbum, la
edición y la duración. También puede resolver un conflicto entre ediciones
cuando ese es el único impedimento. El inspector muestra el motivo del
desempate y avisa si la búsqueda se quedó sin candidatos antes de consultar
al modelo.

Si existe `auditoria_song/auditoria.csv`, el programa consulta las entradas
confirmadas con el mismo artista y título, un ID de YouTube y otra fuente
de catálogo. Si la búsqueda queda sin candidatos aptos puede consultar los
metadatos de ese ID y volver a aplicar los filtros. Para elegir otro informe
usa `--catalogue-references archivo.csv`. Para ignorarlo usa
`--no-catalogue-references`. Las elecciones manuales siguen teniendo prioridad.

Para aplicar la nueva selección a los fallos ya guardados sin repetir la
lista completa, ejecuta `ytdl retry --decider --skip-existing`.

## Cómo elegir una grabación sin parar el lote

Desde **Descargas**, puedes corregir una búsqueda o selección fallida
en cuanto la canción aparezca como fallida. Las demás canciones siguen
avanzando mientras escuchas las opciones y descargas la que prefieres.

1. Pulsa **E** para ver las fallidas. Elige la canción. Con **[** y **]**
   puedes explorar los candidatos del inspector y con **A** seleccionar
   el que estás viendo. Para comparar antes de elegir, pulsa
   **C** o, mientras el lote sigue en curso, **R**.
2. La tabla muestra título, intérprete o canal, duración, fuente y puntos.
   **↑** y **↓** cambian la grabación A. **1** reproduce A, **2** reproduce B
   y **Espacio** detiene la escucha. Pulsa **D** para consultar la evaluación
   disponible. Las advertencias ayudan a distinguir versiones y covers.
3. Si faltan candidatos, pulsa **S**. El campo se abre automáticamente si
   la búsqueda quedó vacía. Escribe una consulta y pulsa **Intro** o déjala
   vacía para ampliar la búsqueda en las fuentes configuradas. Se conserva
   el nombre solicitado en tu lista.
4. Comprueba el canal y el identificador. **Intro** selecciona la fila,
   **A** o **B** seleccionan una ficha. **R** o un segundo **Intro** abren la
   confirmación. En el diálogo, **Intro** confirma y **Esc** cancela.
   Solo para una fallida sin archivo, **Ctrl+D** descarga la
   selección directamente (o la fila activa si todavía no has elegido).
5. La fila sale de **Fallidas** al entrar en la cola manual. Pulsa **E**
   para volver a todas las canciones. Puedes seguir eligiendo mientras se
   procesan las selecciones anteriores. Cuando la grabación se guarda,
   aparece como **Verificada**. Si falla vuelve a **Fallidas**.

Cada elección reserva el próximo cupo disponible de su fuente. El panel
procesa una elección manual a la vez y respeta el máximo de descargas del
lote. Prueba únicamente la grabación que elegiste. Conserva las comprobaciones
de archivo, duración y huella que correspondan. Si ya hay un archivo en el
destino, la selección en curso lo conserva. El reemplazo deliberado sigue
disponible desde la revisión con copia de seguridad.

Las selecciones aprobadas se guardan en las reglas de la canción. Para
YouTube se fija el ID, y las demás fuentes necesitan un identificador o
una página pública de la pista. Si el lote termina mientras comparas, el
panel puede completar la elección desde la misma pantalla.

## Cómo interpretar los fallos

En **Descargas**, pulsa **/** y escribe `403` para ver los accesos denegados.
Desde 110 columnas el resumen también muestra cuántas canciones del lote
tienen ese error. Abre el inspector con **Intro** para revisar el ID elegido.

| Estado | Significado |
| --- | --- |
| Sin resultados | No hay candidatos válidos. Abre **C** y prueba otra consulta. |
| HTTP 403 | El servidor denegó el acceso. Si ya hay un ID elegido, la selección terminó y falló la descarga. |
| Sin elección | Los candidatos no superaron la verificación. Revisa los motivos en la ficha. |
| Error de IA | La evaluación del modelo falló. |
| DRM | La fuente indicó que el contenido está protegido. |

El aviso **Búsqueda al límite** indica que los trabajadores están ocupados y
hay canciones en espera. Por sí solo no explica un error HTTP.

Si usas el entorno del proyecto en PowerShell, puedes abrirlo con
`.\.venv\Scripts\ytdl.exe`. Así evitas usar otra instalación del sistema.
Para probar con dos descargas simultáneas en un lote interrumpido usa
`.\.venv\Scripts\ytdl.exe resume --decider --stage-workers 4 2 2 2`.
Reducir la concurrencia es una prueba de diagnóstico. Un 403 puede persistir.
`resume` continúa las pendientes y `retry` procesa todos los fallos de la cola.

## Control de red y recuperación

Al descargar una lista, el ajuste de red se activa por defecto. Con
`ytdl download song.json --stage-workers 8 3 8 2 --skip-existing`, el tercer
valor fija un máximo de ocho descargas simultáneas. La CPU y la memoria pueden
reducir la capacidad del grupo. Dentro de ese grupo se regula cada fuente.
`--fixed-workers` desactiva los cambios de concurrencia y conserva las pausas
de protección y los reintentos.

En **Descargas**, la línea **Red** muestra la fuente, las transferencias activas,
el límite actual y el máximo, junto con el resultado de los intentos. Un mismo
tema puede generar varios intentos. El contador de fallos de la cabecera solo
incluye resultados definitivos. La velocidad total sigue en la cabecera.
Desde 110 columnas y 31 filas se muestra la línea completa. La vista de
dos filas resume el límite o la pausa dentro de **Actividad**. La vista de
una fila y el modo simple ocultan estos datos.
En **Actividad** se registran los cambios de límite, las pausas y la recuperación.

- **Espera de red** indica que se espera un cupo o una prueba de recuperación.
  Dos fallos de red entre los últimos cinco intentos reducen el límite a la
  mitad. Cada cuatro aciertos seguidos vuelve a subir en una unidad. Si ya había
  más transferencias activas que el nuevo límite, se dejan terminar.
- **Pausa** se activa tras tres fallos seguidos o un HTTP 429. Tras 15 segundos
  se permite una sola prueba. Si falla por red, la espera se duplica hasta
  dos minutos. Un fallo aislado de acceso HTTP 403 se reserva para el final.
- **Para el final** conserva el video elegido. Los cortes de conexión, tiempos
  agotados y errores 5xx admiten un reintento con espera aleatoria y, si falla,
  uno al terminar el lote. No se repiten la búsqueda ni la selección del modelo.
  La cola de reintentos recibe el resultado definitivo de la canción.
- **Reanudada** indica que se retomó una transferencia parcial. Las descargas
  incompletas se guardan en `.ytdl-parts` dentro de la carpeta de salida. La
  clave separa artista, canción, URL, calidad y formato. Si el servidor no
  acepta el rango solicitado, yt-dlp puede empezar desde cero.

Consulta la [comparación con 49 grabaciones](prueba-403/adaptativa/README.md).

## Qué revisar antes de aceptar una canción

1. En **Descargas**, selecciona la canción con las flechas y pulsa Intro. Compara
   el título pedido con el título publicado, el canal, la duración, el álbum y el ID.
   Las señales visibles dependen de los metadatos devueltos por cada fuente.
2. Pulsa `[` y `]` para comparar candidatos. El registro elegido puede diferir
   del primero de la lista. Navegar entre propuestas solo cambia la vista.
   La puntuación del modelo sirve para ordenarlas. La probabilidad de aceptación
   aparece por separado cuando existe calibración.
3. Cuando termine el lote, abre **Revisión**. Pulsa `L` para escuchar o detener un
   fragmento del archivo local. La duración predeterminada es de 12 segundos y se
   puede ajustar con `--review-clip-seconds`.
4. Pulsa `A` para aceptar o `X` para rechazar. **Intro** confirma y **Esc**
   cancela. La corrección se aplica a la grabación local y se guarda en
   las reglas de selección. Un rechazo conserva el archivo y registra la decisión.
   En una fila sin archivo, **C** permite elegir una grabación. Las correcciones
   se habilitan al terminar el lote, fuera de la simulación y la verificación.

### Revisión continua

En la pantalla de inicio elige **Revisar biblioteca** y, si quieres,
una lista JSON. Si dejas la lista en blanco se usa toda la biblioteca.
Puedes cambiar el alcance con **B** en **2 Revisar**.

| Alcance | Canciones incluidas |
| --- | --- |
| **Parcial** | Grabaciones con alertas, archivos ausentes y descargas fallidas, incluidas las que solo figuran en la cola de reintentos |
| **Completa** | Todas las anteriores, las ya verificadas o elegidas por ti, las demás descargas y los títulos de la lista que aún no tienen registro |

El formulario y la pestaña de revisión después de una descarga empiezan en
**Parcial**. El comando `ytdl review` abre **Completa** en el panel. Para
limitarlo usa `--review-scope partial` o `--review-only-suspects`.

La ficha muestra el motivo, el título publicado y la fuente cuando se conocen.
**Intro** amplía el detalle. Pulsa **C** para comparar, buscar otra versión
o elegir una grabación para una descarga fallida. **Esc** vuelve a la canción
sin cambiarla. Una elección confirmada avanza a la siguiente ficha.

Al elegir otra versión, puedes seguir revisando mientras se descarga en
segundo plano. Los cambios se procesan de uno en uno, en el orden en que
los confirmaste. Cada canción cuenta como revisada cuando se verifica y
guarda la nueva versión.

- **J** muestra la descarga activa, las que esperan y los cambios fallidos.
  Vuelve a pulsar **J** para recuperar tu filtro y posición.
- Si falla un cambio, se conserva el archivo anterior y la canción vuelve
  a la lista. Pulsa **C** para volver a elegir una versión.
- **Q** y luego **P** guarda la cola y cierra el panel. Con **Q** e **Intro**
  puedes esperar a que terminen y cerrar. Si alguna falla durante la espera,
  el panel sigue abierto. **Esc** vuelve a la revisión.

Cada confirmación se guarda en `.ytdl-history.sqlite3` antes de pasar a la
siguiente canción. Aunque se interrumpa el programa, al abrir la misma
carpeta de salida en **Revisión** se recuperan las versiones pendientes,
incluso si eliges otra lista. Se mantienen el orden, el formato y la calidad.
Una transferencia interrumpida vuelve a empezar desde el principio.

Si abres **Descargas**, el lote reserva esas canciones para la revisión y
reanuda los cambios al terminar las demás descargas. **Simulación** y
**Verificación** dejan la cola en espera. Si cambió el archivo original o su
ficha, el panel conserva el archivo y muestra el conflicto en **J**.

Para organizar la revisión puedes usar estos atajos.

- **N** marca la ficha como vista sin aprobar ni rechazar la grabación.
- **S** aplaza una ficha y la mueve al final de la cola. En una ficha aplazada
  o revisada, **S** la devuelve a la cola para retomarla.
- **E** muestra las fallidas y **D** muestra las revisadas. **F** cambia el
  filtro. **Motivo** agrupa los casos que quedan por resolver.
- **Ctrl+R** pide confirmación para reiniciar el avance del grupo seleccionado.
  Conserva archivos, historial y decisiones de selección.

La biblioteca guarda el avance por lista en `.ytdl-history.sqlite3`. Ambos
alcances comparten las marcas. Al volver a abrir la lista se recuperan la
posición disponible y los aplazamientos. Si cambia el archivo, la grabación
o el resultado registrado, la ficha vuelve a la cola cuando corresponda.

**V** activa la revisión rápida. En este modo **A** y **X** guardan sin
confirmación. **U** deshace la última marca de vista, aceptación o rechazo de esta sesión si
la ficha, el archivo y las reglas siguen intactos. El historial registra la
rectificación. Los reemplazos de archivos mantienen su propia confirmación y
copia de seguridad. **O** activa la escucha automática al avanzar o al moverte
con las flechas. Solo reproduce archivos locales. Ambos modos empiezan desactivados.

## Comparar y corregir una grabación

![Comparación del tema de Marcos Witt y la grabación con título en portugués](comparacion.png)

Para esta captura se añadió la grabación anterior a los 33 candidatos guardados
de «De Gloria en Gloria». La ficha B indica que solo coincidió el título
alternativo. Un guion indica que la fuente no proporcionó ese dato.

1. Selecciona una canción y pulsa **C**. Si existe un archivo local aparecerá
   en A. Puedes abrir la comparación desde Descargas, Revisión, Biblioteca e
   Historial. Si el estado actual de la canción es **Fallida**, puedes elegir
   desde cualquiera de esas vistas mientras el lote sigue en curso. Las filas
   activas, la Verificación y la Simulación permiten consultar sin guardar.
2. El símbolo **≠** destaca valores distintos. Se omiten los datos que faltan
   en ambas fichas. **F** fija A para recorrer las alternativas en B.
   Cambia A con `[` y `]`, y B con las flechas izquierda y derecha. Si no
   hay suficientes candidatos se abre el campo de búsqueda. Pulsa **S** para
   abrirlo cuando quieras. Intro con el campo vacío amplía la búsqueda en las
   fuentes configuradas. También puedes escribir una consulta de YouTube.
   La comparación conserva el artista y la canción que pediste originalmente.
3. Pulsa **1** o **2** para escuchar un fragmento de A o B. Espacio lo detiene.
   Puedes cambiar de ficha mientras suena la otra. Si el reproductor se cierra
   al arrancar, el panel reintenta una sola vez. Cambiar de fragmento o detener
   la escucha cancela cualquier reintento pendiente.
   El archivo local se reproduce desde el disco. Para YouTube se obtiene
   un enlace de audio temporal al pedir la escucha. La disponibilidad depende
   de la fuente y de las restricciones del video.
4. Pulsa **D** para ver las preguntas y respuestas disponibles, incluidos
   los votos del modelo cuando comparó a los finalistas. Las letras de esos
   votos indican el orden que vio el modelo. Las preguntas originales solo
   están disponibles para evaluaciones guardadas a partir de esta versión.
   Las búsquedas manuales usan la heurística. Pulsa **D** para volver.
5. Selecciona una ficha con **A** o **B**, pulsa **R** y confirma con **Intro**.
   Confirmar el archivo local lo acepta sin una nueva descarga.
   **N** vuelve sin elegir y sin generar rechazos.

Al confirmar un video de YouTube, el panel descarga exclusivamente el ID
elegido en una carpeta temporal. Si falla, mantiene el archivo anterior.
Si supera las comprobaciones, guarda el audio anterior y su ficha en
`.ytdl-backups/original-…/` dentro de la biblioteca. La nueva grabación
se registra como verificada manualmente y su ID queda fijado para futuras
búsquedas de esa canción. Cuando hay señales del ranking disponibles,
la corrección las conserva para el aprendizaje posterior.

## Reanudar un lote

Al cerrar con **Q**, permite que terminen las canciones en curso. Vuelve a
ejecutar `ytdl`, elige la misma biblioteca y selecciona **Reanudar pendientes**.
Se recuperan la lista pendiente del último lote interrumpido y su formato.
Vuelve a elegir el motor y la calidad. La reanudación omite las descargas
existentes registradas. Los fallos se gestionan con **Reintentar fallidas**.
La reanudación se aplica a lotes de descarga del panel y no restaura
opciones avanzadas de la CLI, credenciales ni transferencias por bytes.

## Controles

Los diálogos de descarga, reemplazo, revisión, reintento y cierre se abren con
la acción principal seleccionada. **Intro** confirma y **Esc** cancela.
Usa **←** y **→** para cambiar de botón antes de pulsar **Intro**.

| Tecla | Acción |
| --- | --- |
| `1` a `6` | Descargas, Revisar grabaciones, Biblioteca, Historial, Ajustes y Solicitudes pendientes |
| `V`, `O` | Activar o desactivar la revisión rápida y la escucha automática |
| `B`, `D` | Cambiar de alcance en revisión o consultar las fichas revisadas |
| `J` | Ver descargas y errores de la revisión o volver a la ficha anterior |
| `N`, `Ctrl+R` | Marcar vista sin aprobar o reiniciar el avance |
| `S`, `U` | Aplazar o retomar una grabación y deshacer la última decisión |
| `G` | Alternar el registro de actividad en la vista avanzada |
| `C` | Abrir la comparación A/B de la canción seleccionada |
| `E` | Ver las fallidas en Descargas o Revisión |
| `/`, Intro, Esc | Buscar, volver a la tabla y limpiar el filtro |
| `W` | Alternar en curso, esperas, fallidas y todas |
| `F` | Alternar todas, en curso, con alertas, fallidas, completadas, esperas y omitidas |
| `P` | Pausar o reanudar la entrada de canciones. Las que ya empezaron continúan |
| `R` | Durante el lote, elegir una grabación fallida. Al finalizar, reintentar la búsqueda automática |
| `A` | En una fallida, seleccionar el candidato visible. En Revisión, aceptar el archivo local |
| `Q` | Salir. Si el lote sigue activo se pide confirmación y se espera a las canciones en curso |
| `Q` y luego `P` | Cerrar con cambios de revisión pendientes y reanudarlos al volver |
| `F5` | Recargar el estado y el historial al terminar el lote |
| Intro, Esc | Ampliar el inspector y volver a la tabla |
| `Z`, `<`, `>` | Ampliar la tabla o cambiar el ancho del inspector |
| `M`, `T` | Alternar detalle simple o avanzado y cambiar el tema de la sesión |
| `?`, Ctrl+P | Ver ayuda y abrir la paleta de comandos |

Cada pestaña recuerda la búsqueda, los filtros, la selección y el desplazamiento
durante la sesión. **Esc** cierra el detalle, limpia la búsqueda, sale de la
ampliación, quita el filtro o regresa a la pestaña anterior, en ese orden.
El registro aparece al recibir avisos. **G** permite abrirlo o cerrarlo.

En ventanas de menos de 94 columnas, Intro abre el inspector a pantalla completa.
Por debajo de 25 filas se oculta el registro inferior. El encabezado muestra el
uso del equipo y, si hay espacio, la transferencia de las descargas y el tiempo
medio de inferencia de las canciones terminadas. Los datos de GPU y VRAM
corresponden a la primera GPU NVIDIA cuando NVML está disponible.

## Datos y límites

En **Descargas**, **Biblioteca** muestra el estado guardado de cada canción
y **Ejecución** muestra el avance o resultado del lote actual. Por ejemplo,
una canción puede mostrar **Descargada ⚠** y **Omitida** a la vez.
**Guardadas** cuenta los archivos completados del lote.

**Tu elección** indica que ya seleccionaste o aceptaste esa grabación.
El panel consulta el registro de la canción, las reglas y el historial local.
Para recuperar una elección anterior exige que coincidan artista, canción,
plataforma e ID de la grabación. La comparación A/B también la señala como
**Tu elección anterior**. Una duda automática anterior deja de pedir revisión,
incluso con `--skip-existing`. Los conflictos actuales, como un ID distinto,
un rechazo o un archivo duplicado, se siguen mostrando en el detalle.

**Descargada ⚠** indica que el archivo se guardó y que hay una señal sobre la
grabación que conviene comprobar. El inspector muestra la señal y el estado
de la huella acústica. Una huella desactivada o sin coincidencia queda como
información, salvo que haya otra señal de selección o de auditoría.
El filtro **Fallidas** muestra los fallos de esta ejecución. **Omitidas**
incluye tanto los archivos existentes como las fallidas excluidas al inicio.
El progreso indica cuántas quedaron fuera del lote. Para localizar una
fallida anterior omitida, busca `fallida` o el motivo con **/** y pulsa
**Intro** para consultar el detalle.

En **Revisión** se muestran primero las alertas. Los archivos **sin
confirmar** se ofrecen para comprobación opcional. **Sin archivo** indica
que una descarga registrada ya no está disponible en disco. **Comprobada**
indica que se revisó el archivo. **Verificada** se usa cuando consta también
una confirmación de la grabación por huella o revisión manual.

**Biblioteca** consulta el estado del directorio de salida. **Revisión** se limita
a la lista indicada. **Historial** guarda las decisiones del panel, incluidas las
simulaciones, en `.ytdl-history.sqlite3` bajo el directorio de salida. La vista
consulta las 2.000 entradas más recientes y guarda hasta 20 candidatos por intento.
Las correcciones humanas se conservan además en el archivo de reglas configurado.
El tema, la vista simple o avanzada y el ancho del inspector se guardan por
biblioteca al cerrar. El formulario guarda la lista, la carpeta, el formato,
la tasa y el número de trabajadores en `.ytdl-terminal.json` en el directorio
desde el que abriste el programa.

Usa `--cli` o `--no-tui` para mantener la salida lineal y `--quiet` para silenciar
los mensajes habituales. Si la entrada o la salida se redirige, el panel no
se abre automáticamente. `--tui` exige una terminal interactiva. Las consultas
locales, las URL, la reparación y los diálogos de `--interactive` o `--select`
usan salida lineal. Reanudar una sesión requiere el panel.

## Cómo revisar una decisión

En el detalle de una canción, **Decisión** resume qué favoreció al candidato,
cuántas alternativas se examinaron y cuáles fueron los motivos de descarte más
frecuentes. Cuando hay una segunda búsqueda, se muestra qué la motivó y cuántos
candidatos nuevos aportó. La vista avanzada incluye las consultas. En una
simulación, **ID propuesto** identifica la primera opción. Si aparece **Revisar**,
todavía falta confirmar su identidad o edición.

Para comprobar la biblioteca, indica la carpeta que contiene `.download_state.json`.

```powershell
ytdl --audit-library --output ./downloads
ytdl --file song.json --output ./downloads --tui --review --active-review
```

La primera orden genera `selection_audit.json` para toda la carpeta. La segunda
abre la cola de la lista indicada y recalcula los motivos con el estado actual.
Si usas reglas propias, pasa el mismo `--selection-rules` en ambas órdenes.
Un mismo ID puede aparecer en dos pedidos legítimos. Compara las fichas con
`C` antes de decidir. [Detalles y pruebas de la fase 6](evaluaciones/FASE6.md).

## Comparación acústica y rendimiento

En la pantalla A/B pulsa **H** para comparar las huellas. Si una opción es
remota se obtiene una muestra temporal. El aviso muestra el resultado, los
tramos coincidentes y el error de bits. Una coincidencia incluye el desfase.
La decisión de guardar o rechazar sigue siendo tuya.

En **Tiempos** puedes distinguir la espera por recursos, la transferencia,
los reintentos y el procesamiento. Para ver los últimos lotes y la proporción
de grabaciones aceptadas entre las revisadas abre otra terminal en el proyecto.

```powershell
ytdl --performance --output ./downloads
```

[Guía de la fase 7 y límites de la comparación](evaluaciones/FASE7.md)
