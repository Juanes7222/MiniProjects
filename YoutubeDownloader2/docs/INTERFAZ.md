# Diseño funcional del descargador

[Recorrer la maqueta interactiva](./flujo.html) · [Ver la pantalla de proceso](./vista-proceso.png)

La maqueta ilustra la supervisión, comparación de ediciones, decisiones reversibles y consulta de actividad. La importación, reproducción A/B, biblioteca y gestión de trabajos reales corresponden a la propuesta de producto.

## La decisión de diseño

Al abrir la aplicación vuelves al último lote, a la misma canción y con el mismo filtro. Si nunca la has usado, ves las opciones de importar un JSON, pegar una lista o abrir una biblioteca. Si hay una interrupción, primero ves qué quedó guardado, qué se puede continuar y qué necesita tu intervención.

La pregunta que organiza la pantalla es **«¿qué necesita mi atención y por qué?»**. El trabajo sigue mientras revisas una canción. El orden de la fila que estás leyendo se mantiene aunque otras terminen. Puedes pasar de la lista a la evidencia y volver sin perder posición.

## Qué deberías poder hacer

| Momento | Información imprescindible | Acción principal |
|---|---|---|
| Preparar | Canciones únicas, duplicados, entradas dudosas, existentes y destino | Previsualizar cambios antes de iniciar |
| Supervisar | Cuántas terminaron, cuántas siguen activas y cuáles esperan una decisión | Filtrar el lote y abrir una canción |
| Verificar | Lo solicitado, qué eligió el motor, por qué y qué archivo existe | Comparar y escuchar alternativas |
| Corregir | Impacto sobre esta ejecución, el archivo anterior y próximas búsquedas | Elegir, descartar o aplazar sin perder el original |
| Recuperar | Último paso correcto, incidencia y posibilidades de reintento | Reintentar solo lo afectado |
| Auditar | Secuencia de intentos, cambios de versión y acciones personales | Reconstruir el resultado y exportarlo |

### 1. Preparar el lote

- Soltar un archivo, pegar títulos o elegir una lista guardada. Vista previa con artista, título, álbum, idioma y versión opcionales. Editar una copia de trabajo y mostrar el cambio antes de guardar una lista nueva.
- Distinguir un duplicado exacto de dos grabaciones con el mismo título. Agrupar las posibles coincidencias y explicar qué se conservaría. Permitir mantener las dos ediciones.
- Seleccionar destino, formato, calidad y política para archivos existentes. Mostrar el espacio disponible, dependencias que faltan y qué comprobaciones se podrán ejecutar. Separar consultas a catálogos, inferencia local y servicios externos. Mantener los modelos remotos desactivados mientras rija la preferencia local.
- Ofrecer **Vista previa** para ensayar la búsqueda sin guardar música. Explicar que puede consultar catálogos y que todavía no verifica el audio. El botón de inicio indica el número de solicitudes que se procesarán.

### 2. Proceso

La cabecera identifica lote, hora de inicio, tiempo transcurrido, progreso y último evento recibido. Al hacer clic en un contador se aplica el filtro correspondiente. La lista central tiene búsqueda sin distinción de tildes, filtros acumulables y orden estable. Sus columnas muestran canción e intérprete, etapa, evidencia y próxima acción. El panel lateral se abre sin tapar la tabla en escritorio. En una ventana estrecha pasa a una vista de detalle con regreso a la fila original.

El progreso global cuenta **solicitudes con un resultado para esta pasada** entre las solicitudes del lote. Una canción enviada a revisión cuenta como procesada y sigue pendiente de decisión. Por ejemplo, de diez solicitudes, cuatro guardadas, dos en revisión y un fallo equivalen a siete procesadas. Quedan tres en curso o en espera. Una canción solo ocupa una categoría de progreso. Puede tener varias advertencias.

Cada fila distingue tres aspectos independientes.

| Aspecto | Estados de ejemplo |
|---|---|
| Trabajo | En cola, buscando, comparando, verificando, descargando, finalizando, terminada, interrumpida |
| Archivo | Sin archivo, temporal, existente, guardado, reemplazo pendiente, fallo de escritura |
| Identidad | Sin comprobar, evidencia parcial, conflicto, huella coincidente, aceptada por ti, rechazada por ti |

Mostrar bytes, velocidad y porcentaje solo en una transferencia con tamaño conocido. Para búsquedas e inferencia mostrar actividad, tiempo y cola. Si el progreso deja de llegar, comunicar la hora del último evento y ofrecer reconexión antes de declarar un fallo. La pausa debe indicar si aún hay transferencias en curso. Detener de forma segura conserva lo finalizado y deja identificadas las tareas interrumpidas.

### 3. Revisión y comparación

La ficha empieza por el motivo en lenguaje sencillo y una acción posible. Después vienen tres vistas.

- **Versiones.** Comparación A/B con título principal, intérpretes y roles, canal, álbum, año, idioma, duración, tipo de interpretación, fuente e ID. Resaltar las diferencias. Mostrar primero las dos relevantes y permitir ver todas, incluidas las descartadas con su motivo. Distinguir la propuesta inicial, la elegida y la que se guardó tras un reemplazo.
- **Evidencia.** Para cada comprobación indicar coincidencia, contradicción, resultado inconcluso, fallo técnico u omisión y su causa. Separar sello de verificación humana, huella acústica, voz, idioma y controles del archivo. Una puntuación se escribe en puntos. Solo se presenta una probabilidad humana cuando corresponde al modelo y a la calibración disponibles. Las preguntas, respuestas, reglas y tiempos se despliegan bajo demanda.
- **Recorrido.** Orden cronológico de consultas, candidatos encontrados, descartes, verificaciones, reintentos, cambios de fuente, escritura y correcciones. El usuario puede localizar el archivo o copiar la referencia exacta del intento.

**Escucha A/B propuesta.** Un solo reproductor, cambio entre pistas en el mismo segundo cuando sea posible, volumen compartido, desplazamiento de diez segundos y selección de un fragmento con voz. Si las introducciones difieren se permite ajustar el punto inicial de cada pista. Avisar cuando la muestra esté incompleta, falte el audio o se necesite una consulta de red. Nunca reproducir dos versiones a la vez.

**Ejemplo de Marcos Witt.** El título solicitado es «De Gloria en Gloria». La edición de *Tú y Yo (En Vivo)* dura 3:54 y la de *Você e Eu* dura 3:55. La diferencia de un segundo apenas ayuda. Mostrar el título portugués, el alias español y el rechazo anterior. Mantener visible la edición descartada para explicar la decisión. No afirmar que se ha identificado el idioma cantado si solo se conoce el título. Elegir una fuente la devuelve a verificación. La escucha y la aceptación humana tienen registro propio.

**Ejemplo sin coincidencia.** Para «Alza Tu Voz» mostrar por qué «Alza Tus Ojos» es otro título. Permitir editar la petición, probar otro artista, descartar la propuesta o dejarla pendiente. Ninguna de estas acciones modifica silenciosamente el listado original.

**Corrección segura.** Aplicar solo a este intento por defecto. Para recordar una preferencia, enseñar su alcance por artista, canción, plataforma e ID. Si hay archivo anterior, conservarlo hasta verificar el sustituto. Deshacer una preferencia y restaurar un archivo son operaciones distintas. Evitar la aprobación masiva de casos dudosos. Permitir reintentos agrupados de errores técnicos con una vista previa de alcance.

### 4. Historial y biblioteca

- Historial por lote, canción e intento. Al volver tras un cierre, distinguir una operación terminada de una interrumpida. Comparar dos ejecuciones para detectar si cambió la fuente, el modelo, la regla o la decisión humana.
- Resumen final con cifras conciliadas, incidencias agrupadas, duración de cada etapa, enlaces al archivo y exportación JSON o CSV. Botones para revisar dudas y reintentar fallos por separado.
- Biblioteca en una segunda entrega. Auditar archivos existentes, faltantes o duplicados y comparar la grabación guardada con la petición original. Distinguir cambio de etiquetas de reemplazo de audio. Eliminar requiere confirmación con nombre y ubicación.
- El registro técnico se consulta desde cada intento. Ocultar claves, cookies, rutas privadas y enlaces temporales de los informes compartibles.

## Reglas de experiencia

- Teclado con flechas para recorrer filas, Enter para abrir, Escape para volver y espacio para reproducir cuando el reproductor tenga el foco. Atajos visibles y desactivados mientras se escribe. Confirmación explícita para acciones permanentes.
- Estados con texto e icono además de color, foco visible, tamaño de texto ajustable y opción de reducir movimiento. Anunciar por lector de pantalla las transiciones importantes y agrupar eventos de transferencia.
- Evitar saltos de selección al actualizarse una fila. Al resolver un caso, ofrecer el siguiente y conservar la posibilidad de volver. Las notificaciones se reservan para finalización, bloqueos o acciones que requieran intervención.
- En vez de lanzar un diálogo por cada error, agrupar por causa. Si falla la herramienta de audio, explicar cuántas canciones afecta y dejar continuar las demás cuando sus reglas lo permitan.

## Qué construir primero

1. **Consulta sin escritura.** Proceso, filtros, detalle, historial básico y lectura de estados existentes. Validar con lotes largos y reinicio de la ventana.
2. **Control del lote.** Importación, vista previa, inicio, progreso en vivo, detención segura y reintentos dirigidos. Validar que recargar la ventana no cambie el proceso ni duplique trabajo.
3. **Revisión.** Escucha A/B, reglas reversibles, correcciones, revisión activa opcional y reemplazo protegido. Validar que el rechazo de la edición portuguesa sobreviva al reinicio y que el audio anterior siga disponible si la nueva versión falla.
4. **Biblioteca y diagnóstico.** Auditoría de archivos, duplicados por grabación, comparación entre lotes, informes, costes de inferencia y rendimiento de modelos.

Antes de diseñar más pantallas comprobaría si los usuarios pueden localizar una canción problemática sin buscar entre mensajes, explicar por qué se eligió una versión y resolver un fallo de red sin repetir lo que ya se guardó.

## Datos y herramientas

El punto de conexión es [DownloaderEvents](../ytdl_core/events.py). [DownloadResult](../ytdl_core/result.py), el [estado por canción](../ytdl_core/state.py), el [registro de decisiones](../ytdl_core/core.py) y la [revisión manual](../ytdl_core/cli/review.py) ya cubren buena parte de la información. El motor requiere ampliaciones para exponer pausa real, reanudación precisa y un historial completo. El archivo de estado conserva el resultado más reciente y el registro de calibración es opcional. Las ejecuciones antiguas pueden carecer de candidatos o tiempos. Mostrar «Sin registro» en esos campos.

**Arquitectura propuesta.** El motor Python mantiene la propiedad de cada trabajo. Un adaptador convierte los eventos de los hilos en mensajes de lote, solicitud e intento. Asignar los identificadores antes de la búsqueda, incluso para duplicados, omisiones y fallos tempranos. Registrar número de secuencia, fecha, etapa, acción, motivo y referencia de candidato. Guardar las transiciones importantes en SQLite y limitar las actualizaciones de transferencia visibles a unas pocas por segundo. Al reconectar, cargar un resumen y reproducir los eventos posteriores. Las acciones del usuario llevan un identificador único y la versión de la decisión para impedir aplicar dos veces una corrección.

**Interfaz local primero.** Servir la aplicación y su API desde el mismo origen en la interfaz de bucle local, con sesión, validación de origen y acceso a archivos por identificadores autorizados. Los controles envían órdenes HTTP. El motor publica progreso mediante [eventos de servidor de FastAPI](https://fastapi.tiangolo.com/tutorial/server-sent-events/). La continuidad tras un cierre requiere persistir los eventos y mantener separado el ciclo de vida del proceso.

| Necesidad | Elección y criterio |
|---|---|
| Lista y panel coordinados | [React con TypeScript](https://react.dev/learn/typescript) y [Vite](https://vite.dev/guide/) para componentes y eventos tipados |
| Miles de canciones | [TanStack Virtual](https://tanstack.com/virtual/latest/docs/introduction) para dibujar solo las filas próximas al área visible |
| Escucha | [WaveSurfer.js](https://wavesurfer.xyz/docs/) sobre fragmentos locales de FFmpeg y una sola salida de audio |
| Transiciones de panel y estado | CSS para cambios simples y [Motion](https://motion.dev/docs/react-accessibility) donde facilite seguir el cambio y respete la reducción de movimiento |
| Ventana nativa opcional | Evaluar [pywebview](https://pywebview.flowrl.com/guide/usage.html) si basta con una ventana sobre la interfaz local o [Tauri](https://v2.tauri.app/develop/sidecar/) si se necesita empaquetar el motor como ejecutable auxiliar |
| Alternativa íntegramente en Python | [PySide6](https://doc.qt.io/qtforpython-6/) si el requisito principal pasa a ser una aplicación nativa de Qt |

**Comprobación local.** En una carpeta temporal se compiló una prueba de React, TypeScript, Vite y Motion. Edge recibió por FastAPI y SSE los resultados de 11 búsquedas guardadas, con 439 candidatos después del filtro de duración. El adaptador invocó el evento de clasificación manualmente con la salida del clasificador real. Una lista sintética de 2.000 filas llegó hasta la última manteniendo 11 filas montadas en la ventana de prueba. WaveSurfer abrió un MP3 sintético local de 60 segundos y se desplazó al segundo 24. Quedan por validar la concurrencia sostenida, la recuperación tras reinicio, la sincronización A/B real y el empaquetado de escritorio. La maqueta utiliza HTML independiente y datos de demostración. No requiere instalar la pila propuesta.
