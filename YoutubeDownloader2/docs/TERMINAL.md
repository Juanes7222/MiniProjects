# Panel de terminal

El panel se abre con `--tui` en una terminal interactiva. En Windows puedes usar
PowerShell en Windows Terminal. Para instalarlo en un entorno nuevo, ejecuta
`python -m pip install -e ".[tui]"` desde la carpeta del proyecto. FFmpeg sigue
siendo necesario para el procesamiento de audio. Para escuchar fragmentos también
necesitas `ffplay`.

![Panel de terminal con la búsqueda de De Gloria en Gloria](terminal.png)

La captura muestra una simulación con once conjuntos de candidatos guardados. El
inspector indica qué grabación propuso la heurística. El resultado puede variar
cuando cambian las fuentes.

## Elige cómo empezar

Los comandos usan el directorio de salida habitual. Si tu biblioteca está en otro
lugar, añade `--output "ruta"` en cada ejecución.

| Objetivo | Comando |
| --- | --- |
| Explorar canciones ya registradas sin iniciar búsquedas | `ytdl --file song.json --tui --review` |
| Dar prioridad a conflictos y finalistas cercanos | `ytdl --file song.json --tui --review --active-review` |
| Buscar candidatos sin descargar audio ni iniciar modelos | `ytdl --file song.json --tui --dry-run` |
| Comprobar archivos locales y generar el informe | `ytdl --file song.json --tui --verify --report json` |
| Iniciar el lote de descargas | `ytdl --file song.json --tui --skip-existing` |
| Procesar la cola de reintentos | `ytdl --tui --retry --skip-existing` |

El lote **empieza al abrir el panel** salvo en revisión. Las solicitudes idénticas
de un mismo artista se procesan una vez. La simulación consulta las fuentes y
puede actualizar la caché y el historial local. La descarga usa el motor habitual.
Puedes añadir `--decider` o `--kev` para usar el proveedor local que tengas configurado.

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

## Controles

| Tecla | Acción |
| --- | --- |
| `1` a `5` | Descargas, Revisión, Biblioteca, Historial y Ajustes |
| `/`, Intro, Esc | Buscar, volver a la tabla y limpiar el filtro |
| `F` | Alternar todas, en curso, por revisar, fallidas y listas |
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
Las preferencias visuales duran hasta cerrar el panel.

`--tui` y `--quiet` son modos separados. Para descargas por URL, reparación y
los diálogos de `--interactive` o `--select`, utiliza la CLI tradicional.
