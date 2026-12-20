# Concurrencia de red en 49 grabaciones

**Los dos modos completaron las 49 grabaciones.** El 17 de diciembre de 2026
se volvió a descargar cada uno de los 49 videos de la [prueba anterior](../README.md)
con un máximo de ocho trabajadores por modo. YouTube devolvió un único 403
en la sesión nueva. El reintento al final del lote recuperó el archivo.

| Configuración | Primer intento | Resultado final | HTTP 403 | Cortes 10054 | Tiempo de pared |
| --- | ---: | ---: | ---: | ---: | ---: |
| 8 fijos, sesión anterior sin reintentos | 39/49 | 39/49 | 1 | 9 | 24 min 27 s |
| 8 fijos, sesión nueva | 49/49 | 49/49 | 0 | 0 | 1 min 36,25 s |
| Adaptativa, máximo 8, sesión nueva | 48/49 | 49/49 | 1 | 0 | 1 min 51,29 s |

La diferencia entre las dos sesiones no permite atribuir una mejora de
velocidad al algoritmo. La red fue mucho más estable el segundo día. El control
fijo también completó todo el repertorio. En esta sesión el modo adaptativo
tardó 15,04 segundos más, de los que 13,97 correspondieron a la segunda
pasada. **La prueba real confirmó la recuperación de un 403 aislado. No se
alcanzó el umbral de reducción de concurrencia en YouTube.**

## Qué se midió

Se cruzaron los 49 identificadores anteriores con las URL de la biblioteca
y se usaron los mismos videos en ambos modos. El orden fue adaptativo y fijo
para 25 canciones, fijo y adaptativo para las 24 restantes. Se usaron los
mismos reintentos, pausa por fuente, formato MP3 a 192 kb/s y versiones
de yt-dlp 2026.12.12 y EJS 0.9.0. Se ejecutó el controlador de transferencias
con la función de descarga del proyecto, sin búsqueda, modelos ni cambios de
candidato. Cada modo tuvo su propia carpeta temporal.

La sesión abarcó 99 intentos entre las 17:23 y las 17:26 en Bogotá. Se
decodificaron por completo 98 archivos con FFmpeg. Las 49 parejas coincidieron
en tamaño y cada duración se desvió menos de un segundo de la referencia.
Los archivos de prueba se eliminaron. La comparación mide la transferencia,
sin evaluar la interpretación musical ni verificar la autoría.

El primer intento adaptativo para «Palabras de Verdad» de Abel Zavala
(`ET5gdvVDji8`) recibió un 403 a los 6,26 s. La segunda pasada usó el mismo
ID y produjo un MP3 de 528,92 s frente a los 529 s previstos.

## Verificación independiente del ajuste

1. **Servidor HTTP local.** Se iniciaron ocho solicitudes simultáneas y se
   provocaron dos respuestas 503. Las 49 tareas terminaron en 51 solicitudes.
   El límite siguió la secuencia 8 → 4 → 5 → 6 → 7 → 8. Cada nueva admisión
   respetó el límite vigente. En otra prueba, el servidor interrumpió un audio
   y se comprobó la solicitud HTTP de rango sobre el archivo parcial.
2. **Reproducción sin red.** Se introdujeron los 147 resultados anteriores en
   el controlador en orden de finalización, con un reloj simulado. Con máximo 8,
   la primera reducción llegó tras el intento 8 y el límite volvió a 8 tras el
   intento 27. Con máximo 4 hubo tres pausas y tres reaperturas. Esta prueba
   muestra las decisiones del controlador a partir de resultados conocidos.
   No predice cuántas descargas habrían tenido éxito con otros tiempos.
3. **Aplicación.** Las pruebas del lote secuencial y paralelo verifican que la
   decisión se conserva y cada canción publica exactamente un resultado. El
   panel se prueba con 10 y 2.000 filas.

## Datos y reproducción

- [Comparación por canción](comparacion.csv)
- [Eventos de las descargas reales](intentos.jsonl)
- [Cambios de límite al reproducir el historial](reproduccion.json)
- [Herramienta de medición](../../../tools/benchmark_adaptive.py)
- [Pruebas del controlador y de HTTP local](../../../tests/test_transfer.py)

Desde la raíz del proyecto, estos comandos ejecutan las comprobaciones locales.

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_transfer.py tests/test_tui_workers.py -q
.\.venv\Scripts\python.exe -m tools.benchmark_adaptive --replay docs/prueba-403/intentos.jsonl --workers 8
```

El siguiente comando inicia descargas reales en ambos modos para las entradas
HTTP 403 presentes en la cola en ese momento. Requiere un archivo de salida nuevo.

```powershell
.\.venv\Scripts\python.exe -m tools.benchmark_adaptive --run --workers 8 --report comparacion-nueva.jsonl
```
