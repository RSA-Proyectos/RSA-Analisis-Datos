---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/visualizar_series_coordinometros.py
temas: [coordinometro, visualizacion, plotly, series-temporales, html]
generado: 2026-12-21
---
# visualizar_series_coordinometros.py — Contexto para Agentes IA

> Generador de tablero HTML interactivo 100 % offline (Plotly WebGL) con gráficas sincronizadas de desplazamiento en milímetros y ancho óptico en píxeles para las 10 estaciones de coordinómetros.

**Ruta**: `src/coordinometros/visualizar_series_coordinometros.py`  
**LOC**: 512 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `plotly`  
**Proceso**: Ejecutable vía Opción 5 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Lee los CSV consolidados (`*_serie_completa.csv`) o anuales (`*_<AÑO>.csv`) desde `Resultados/`, extrae una única copia local de `plotly.min.js`, genera un HTML ligero WebGL por estación y compone un tablero maestro `index_coordinometros.html` con navegación lateral.

```mermaid
flowchart LR
    A["Resultados/<LADO>/<ESTACION>/*.csv"] --> B["Media móvil temporal (ventana en horas)"]
    B --> C["Plotly Scattergl 2 filas sincronizadas (mm + px)"]
    C --> D["Graficas/<ESTACION>.html + plotly.min.js"]
    D --> E["Graficas/index_coordinometros.html"]
```

---

## Configuraciones / Variables de Entorno

- `RESULTADOS_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Resultados`
- Salida por defecto: `<RESULTADOS>\Graficas\`
- Flags CLI: `--origen`, `--salida`, `--estacion`, `--anio`, `--ventana-horas` (defecto `24.0`), `--no-abrir`.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `_media_movil_temporal()` | Calcula media móvil centrada en tiempo real (horas) respetando brechas temporales de datos. |
| `generar_grafica_estacion()` | Crea la figura de 2 subgráficos sincronizados: Desplazamiento [mm] (`AMBOS`, `UNIBORDE`, `ALERTA_ANCHO`, media móvil) con tooltip de archivo `.jpg`, y Ancho [px] vs `W0`. |
| `generar_dashboard_maestro()` | Construye `index_coordinometros.html` con barra lateral de métricas por estación y visor en `iframe`. |

---

## Limitaciones Conocidas / TODOs

- Si se invoca con `--estacion <EST>`, `index_coordinometros.html` se regenera mostrando únicamente esa estación; para mantener todas las estaciones en la barra lateral debe invocarse sin `--estacion`.
