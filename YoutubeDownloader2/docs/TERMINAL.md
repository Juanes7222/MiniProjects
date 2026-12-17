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
de audio o altura de video y el número de trabajadores. Pulsa **Abrir**.
La pantalla inicia en revisión para evitar descargas accidentales. También
puedes saltar el formulario con los comandos que aparecen más abajo.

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
secuencial. La [prueba de carga sin red](../FASE11.md) reproduce las cuatro
etapas en un directorio temporal.

## Cómo interpretar los fallos

En **Descargas**, pulsa **/** y escribe `403` para ver los accesos denegados.
Desde 110 columnas el resumen también muestra cuántas canciones del lote
tienen ese error. Abre el inspector con **Intro** para revisar el ID elegido.

| Estado | Significado |
| --- | --- |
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
4. Pulsa `A` para aceptar o `X` para rechazar. Confirma con el ratón o con Tab e
   Intro. Esc cancela. La corrección se aplica a la grabación local y se guarda en
   las reglas de selección. Un rechazo conserva el archivo y la ficha pendiente.
   Las filas sin archivo se pueden inspeccionar. Las correcciones se habilitan
   cuando existe un archivo y el lote ha terminado, fuera de la simulación.

## Comparar y corregir una grabación

![Comparación del tema de Marcos Witt y la grabación con título en portugués](comparacion.png)

Para esta captura se añadió la grabación anterior a los 33 candidatos guardados
de «De Gloria en Gloria». La ficha B indica que solo coincidió el título
alternativo. Un guion indica que la fuente no proporcionó ese dato.

1. Selecciona una canción y pulsa **C**. Si existe un archivo local aparecerá
   en A. Puedes abrir la comparación desde Descargas, Revisión, Biblioteca e
   Historial. Durante el lote y en Historial, Verificación o Simulación, la
   comparación es de consulta. Para guardar, abre Revisión o Biblioteca
   en una sesión de revisión o tras finalizar una descarga.
2. Cambia A con `[` y `]`, y B con las flechas izquierda y derecha. Si no
   hay suficientes candidatos se abre el campo de búsqueda. Pulsa **S** para
   abrirlo cuando quieras. Intro con el campo vacío amplía la búsqueda en las
   fuentes configuradas. También puedes escribir una consulta de YouTube.
   La comparación conserva el artista y la canción que pediste originalmente.
3. Pulsa **1** o **2** para escuchar un fragmento de A o B. Espacio lo detiene.
   El archivo local se reproduce desde el disco. Para YouTube se obtiene
   un enlace de audio temporal al pedir la escucha. La disponibilidad depende
   de la fuente y de las restricciones del video.
4. Pulsa **D** para ver las preguntas y respuestas disponibles, incluidos
   los votos del modelo cuando comparó a los finalistas. Las letras de esos
   votos indican el orden que vio el modelo. Las preguntas originales solo
   están disponibles para evaluaciones guardadas a partir de esta versión.
   Las búsquedas manuales usan la heurística. Pulsa **D** para volver.
5. Pulsa **A** o **B** para elegir. Cambiar de candidato borra la selección.
   **N** vuelve sin elegir y sin generar rechazos. **R** abre la confirmación.
   Esc cancela. Confirmar el archivo local lo acepta sin una nueva descarga.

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

| Tecla | Acción |
| --- | --- |
| `1` a `5` | Descargas, Revisión, Biblioteca, Historial y Ajustes |
| `C` | Abrir la comparación A/B de la canción seleccionada |
| `/`, Intro, Esc | Buscar, volver a la tabla y limpiar el filtro |
| `W` | Alternar en curso, esperas, fallidas y todas |
| `F` | Alternar todas, en curso, por revisar, fallidas, listas y esperas |
| `P` | Pausar o reanudar la entrada de canciones. Las que ya empezaron continúan |
| `R` | Reintentar una descarga fallida o una búsqueda sin propuesta tras finalizar |
| `Q` | Salir. Si el lote sigue activo se pide confirmación y se espera a las canciones en curso |
| `F5` | Recargar el estado y el historial al terminar el lote |
| Intro, Esc | Ampliar el inspector y volver a la tabla |
| `Z`, `<`, `>` | Ampliar la tabla o cambiar el ancho del inspector |
| `M`, `T` | Alternar detalle simple o avanzado y cambiar el tema de la sesión |
| `?`, Ctrl+P | Ver ayuda y abrir la paleta de comandos |

En ventanas de menos de 94 columnas, Intro abre el inspector a pantalla completa.
Por debajo de 25 filas se oculta el registro inferior. El encabezado muestra el
uso del equipo y, si hay espacio, la transferencia de las descargas y el tiempo
medio de inferencia de las canciones terminadas. Los datos de GPU y VRAM
corresponden a la primera GPU NVIDIA cuando NVML está disponible.

## Datos y límites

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
`C` antes de decidir. [Detalles y pruebas de la fase 6](../FASE6.md).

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

[Guía de la fase 7 y límites de la comparación](../FASE7.md)
