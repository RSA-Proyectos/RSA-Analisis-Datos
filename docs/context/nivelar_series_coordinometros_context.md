---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/nivelar_series_coordinometros.py
temas: [coordinometro, series-temporales, embalse, calibracion, csv]
generado: 2026-12-23
---
# nivelar_series_coordinometros.py — Contexto para Agentes IA

> Nivelador de series temporales de coordinómetros ópticos (Capa 2): enmascara colapsos ópticos severos, gestiona un catálogo auditable de mantenimientos, compensa saltos cortos (`MEDIANA_24H`) y empalma brechas largas mediante regresión robusta Huber Hidrostática–Estacional (`HS_EMBALSE`) con niveles de embalse.

**Ruta**: `src/coordinometros/nivelar_series_coordinometros.py`  
**LOC**: 864 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, stdlib (`argparse`, `csv`, `datetime`, `json`, `math`)  
**Proceso**: Ejecutable vía Opción 7 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Consume los CSV consolidados de Capa 1, el JSON de calibraciones confirmadas y el archivo horario de niveles de embalse (`;`), añadiendo 5 columnas derivadas al final sin modificar las 19 columnas ópticas crudas.

```mermaid
flowchart TD
    A["*_serie_completa.csv (Capa 1)"] --> D["nivelar_estacion()"]
    B["Niveles Chanlud 2019-2026.csv"] --> D
    C["referencia_calibracion_estaciones.json"] --> D
    D --> E["Filtro OPTICA_SEVERA (W fuera de [120, 280] px)"]
    E --> F["eventos_mantenimiento.csv (editable)"]
    F --> G["MEDIANA_24H (<=120 h) + HS_EMBALSE robusto Huber (>120 h)"]
    G --> H["CSV enriquecidos (+5 cols) + modelo_hs_estaciones.csv"]
```

---

## Configuraciones / Variables de Entorno

- `RESULTADOS_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Resultados`
- `NIVELES_DEFECTO`: `E:\Datos Presa Chanlud\Niveles embalse\Niveles Chanlud 2019-2026.csv`
- `CALIBRACIONES_JSON_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Calibraciones\referencia_calibracion_estaciones.json`
- Normalización hidrostática: `H_NORM_MIN = 6.5`, `H_NORM_MAX = 38.0`.
- Columnas Capa 2 añadidas: `nivel_embalse_m`, `id_epoca`, `offset_tara_mm`, `calidad_nivelacion`, `desplazamiento_nivelado_mm`.
- Flags CLI: `--resultados`, `--niveles`, `--calibraciones`, `--estacion`, `--regenerar-eventos`, `--umbral-salto` (defecto `0.30 mm`).

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `cargar_niveles_embalse()` / `interpolar_niveles()` | Lee la serie horaria separada por `;` (>= 2021) e interpola linealmente la cota del embalse al timestamp exacto de cada foto. |
| `detectar_eventos_estacion()` | Auto-detecta saltos `>= 0.30 mm` (con filtro de estabilidad `MAD <= 0.25 mm`) y brechas `>= 14 días`, etiquetando calibraciones confirmadas (`2023-12-20`). |
| `ajustar_hs_conjunto_robusto()` | Regresión IRLS Huber sobre 7 regresores físicos reversibles (polinomio cúbico en $H$ + 2 armónicos anuales) e indicadoras de super-época (sin deriva lineal libre). |
| `nivelar_estacion()` | Ejecuta 2 pasadas (unión local `MEDIANA_24H`, ajuste HS conjunto y refinamiento de gaps de 1–5 días), respetando overrides manuales (`OFFSET_MANUAL`, `IGNORAR`). |

---

## Limitaciones Conocidas / TODOs

- En tramos con oscilación uniborde severa previa al `2023-12-20` (ej. `IZQ-N1-X`), la dispersión residual del modelo HS puede elevarse (`RMSE ~0.55 mm`).
- Los eventos editados manualmente en `eventos_mantenimiento.csv` se preservan mientras no se pase `--regenerar-eventos`.
