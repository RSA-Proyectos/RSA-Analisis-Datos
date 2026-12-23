---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/exportar_entrega_ingenieria.py
temas: [coordinometro, visualizacion, plotly, embalse, csv, html]
generado: 2026-12-23
---
# exportar_entrega_ingenieria.py — Contexto para Agentes IA

> Exportador autocontenido (100 % offline) orientado a Ingeniería Civil que genera promedios diarios en mm con las 3 versiones del procesamiento (Original, Capa 1 y Capa 2), nivel diario del embalse, consolidado matricial, guía `LEEME_INGENIERIA.md` y dashboard interactivo HTML sin paneles ópticos.

**Ruta**: `src/coordinometros/exportar_entrega_ingenieria.py`  
**LOC**: 817 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `plotly`, stdlib (`argparse`, `csv`, `shutil`, `webbrowser`)  
**Proceso**: Ejecutable vía Opción 8 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Lee `*_serie_completa.csv` y `eventos_mantenimiento.csv` en `Resultados/`, reconstruye la serie Original pre-Capa 1 desde los bordes crudos, agrega promedios diarios por equipo y exporta todo dentro de `Resultados\Entrega_Ingenieria\`.

```mermaid
flowchart TD
    A["*_serie_completa.csv + eventos_mantenimiento.csv"] --> B["_reconstruir_desplazamiento_original()"]
    B --> C["Agregación diaria (Original, Capa 1, Capa 2, Embalse)"]
    C --> D["Datos/<EST>_diario.csv + consolidado_diario_coordinometros.csv"]
    C --> E["Graficas/index_ingenieria.html (2 filas sincronizadas + botones)"]
    C --> F["LEEME_INGENIERIA.md"]
```

---

## Configuraciones / Variables de Entorno

- `RESULTADOS_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Resultados`
- `SUBCARPETA_DEFECTO`: `Entrega_Ingenieria` (crea `Datos/`, `Graficas/` y `LEEME_INGENIERIA.md`).
- Flags CLI: `--origen`, `--salida`, `--no-abrir`.
- Orden de botones interactivos en cada gráfica: `Original` → `Capa 1 (Óptica)` → `Capa 2 (Nivelada)` (activo por defecto) → `Comparar las 3`, más toggle `Mantenimientos: SÍ / NO`.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `_reconstruir_desplazamiento_original()` | Reproduce fielmente la fórmula inicial (mediana móvil 31 sin banda física, desempate `±8` vecinos, escala desde `x = 0`) a partir de bordes crudos del CSV. |
| `_agregar_diario_estacion()` | Agrupa mediciones válidas por fecha (`YYYY-MM-DD`) promediando las 3 series en mm y la cota del embalse. |
| `_generar_grafica_ingenieria()` | Genera `<ESTACION>.html` con 2 subgráficos sincronizados (Desplazamiento [mm] + Embalse [m]), botones en 3 niveles verticales sin solapamiento (`t=130`) y rango `3M | 6M | 1A | Todo`. |
| `_generar_index_ingenieria()` / `_escribir_leeme()` | Construye el dashboard lateral offline y la guía de referencia con tabla resumen de rangos pico-a-pico. |

---

## Limitaciones Conocidas / TODOs

- Si el ingeniero civil necesita formato regional Excel (`;` y coma decimal), se requerirá una opción adicional de exportación localizada.
