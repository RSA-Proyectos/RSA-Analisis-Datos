---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/visualizar_series_coordinometros.py
temas: [coordinometro, visualizacion, plotly, series-temporales, embalse, html]
generado: 2026-12-23
---
# visualizar_series_coordinometros.py — Contexto para Agentes IA

> Generador de tablero HTML interactivo 100 % offline (Plotly WebGL) con gráficas sincronizadas de desplazamiento nivelado en milímetros, traza cruda de Capa 1 activable, marcas de mantenimiento, nivel del embalse y diagnóstico de ancho óptico en píxeles.

**Ruta**: `src/coordinometros/visualizar_series_coordinometros.py`  
**LOC**: 644 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `plotly`  
**Proceso**: Ejecutable vía Opción 5 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Lee los CSV consolidados (`*_serie_completa.csv`) o anuales (`*_<AÑO>.csv`) desde `Resultados/` junto con `eventos_mantenimiento.csv`, extrae una copia local de `plotly.min.js`, genera un HTML ligero WebGL de 3 subgráficos sincronizados (o 2 si no hay datos de embalse) por estación y compone `index_coordinometros.html`.

```mermaid
flowchart LR
    A["Resultados/<LADO>/<ESTACION>/*.csv"] --> B["Media móvil temporal (ventana en horas)"]
    E["eventos_mantenimiento.csv"] --> C["Plotly Scattergl 3 filas (mm + embalse + px)"]
    B --> C
    C --> D["Graficas/<ESTACION>.html + plotly.min.js"]
    D --> F["Graficas/index_coordinometros.html"]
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
| `_cargar_eventos_estacion()` | Lee eventos activos (`metodo != IGNORAR`) desde `eventos_mantenimiento.csv` para dibujar líneas verticales de mantenimiento, calibración y brechas HS. |
| `generar_grafica_estacion()` | Crea la figura de 3 subgráficos sincronizados: Desplazamiento nivelado [mm] (con traza `Crudo Capa 1` en leyenda), Nivel del Embalse [m] y Ancho medido [px] vs `W0`. |
| `generar_dashboard_maestro()` | Construye `index_coordinometros.html` con barra lateral de métricas por estación y visor en `iframe`. |

---

## Limitaciones Conocidas / TODOs

- Si se invoca con `--estacion <EST>`, `index_coordinometros.html` se regenera mostrando únicamente esa estación; para mantener todas las estaciones en la barra lateral debe invocarse sin `--estacion`.
