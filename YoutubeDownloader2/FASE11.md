# Fase 11 · Actividad concurrente en la terminal

[Guía de controles](docs/TERMINAL.md#trabajos-en-paralelo) · [Captura con datos simulados](docs/workers.svg) · [Código del ensayo](tools/benchmark_tui.py)

**W** permite comprobar qué está avanzando, qué espera y qué falló. **Intro** mantiene la canción seleccionada en primer plano, incluso si termina. La búsqueda, la verificación, la descarga y el posproceso tienen contadores independientes. La inferencia está incluida en búsqueda. Un reintento puede ocupar una plaza sin transferir datos.

## Respuesta de la tecla W

Tiempo en milisegundos desde que se programa la pulsación de prueba hasta el primer refresco de Textual tras cambiar de vista. Cada fila corresponde a dos lotes de 2.000 solicitudes.

| Workers por etapa | 128×38 mediana | 128×38 máximo | 80×24 mediana | 80×24 máximo |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 38,4 | 72,7 | 31,1 | 69,9 |
| 4 | 30,3 | 86,3 | 27,7 | 86,3 |
| 8 | 38,5 | 127,3 | 28,8 | 93,8 |
| 16 | 40,4 | 91,6 | 33,6 | 70,6 |
| 32 | 60,2 | 127,1 | 29,9 | 79,5 |

Se procesaron las 126 pulsaciones enviadas. Cada lote terminó con 1.962 éxitos y 38 fallos provocados, incluidos en el historial. Se generaron 49 reintentos por lote, además de 42.000 notificaciones de transferencia. Se verificó el resultado individual de todas las solicitudes y el vaciado del registro de trabajos activos y velocidades. El percentil 95 del tiempo de aplicación de eventos fue de 16,5 a 27,3 ms según el lote. Esta última medida excluye el repintado posterior.

[Datos de 128×38](docs/terminal-128x38.json) · [Datos de 80×24](docs/terminal-80x24.json)

## Método y alcance

Se usó Textual en modo de prueba con su bucle de eventos, widgets y teclado. El descargador ejecutó cuatro grupos de hilos reales con igual capacidad por etapa. Cada grupo tenía el tamaño indicado en la tabla, hasta 128 plazas en conjunto. En el uso habitual, `--workers` fija el valor base y cada etapa puede tener un límite distinto.

Los tiempos de espera, las búsquedas, la inferencia, la transferencia y el audio se simularon. Cada ejecución usó una carpeta temporal. Para aislar la interfaz, se desactivó la reducción adaptativa de plazas en estos lotes. Se comprobó por separado la respuesta visual a una reducción de capacidad por memoria, esperas de admisión, saturación y trabajos sin novedades.

La duración simulada por etapa aumenta con la concurrencia para poder interactuar con el panel incluso a 32 workers. Las duraciones totales no comparan el rendimiento de descarga. Se hizo una pasada por configuración. La latencia visible en un emulador de terminal también depende del equipo, de la carga y del coste de dibujar los caracteres en pantalla.

## Repetir sin red

Desde la raíz del proyecto, con las dependencias de la terminal instaladas, ejecuta

```powershell
.venv/Scripts/python.exe -m tools.benchmark_tui --size 128 38 --output .pytest_cache/medicion-grande.json
.venv/Scripts/python.exe -m tools.benchmark_tui --size 80 24 --output .pytest_cache/medicion-compacta.json
.venv/Scripts/python.exe -m pytest -q tests/test_tui_workers.py tests/test_tui.py
```
