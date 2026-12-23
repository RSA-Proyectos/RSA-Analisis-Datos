---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/analizar_series_coordinometros.py
temas: [coordinometro, series-temporales, procesamiento-lotes, calibracion, csv]
generado: 2026-12-23
---
# analizar_series_coordinometros.py — Contexto para Agentes IA

> Analizador por lotes paralelo e incremental (.jpg y .zip) que extrae series temporales de desplazamiento en mm por estación, estabiliza el ancho nominal $W_0$ acotado a banda física (Capa 1), rescata alertas de ancho contra tramos sanos, fusiona imágenes preprocesadas y ofrece recalibración rápida de Pasada 2 (`--recalibrar-csv`).

**Ruta**: `src/coordinometros/analizar_series_coordinometros.py`  
**LOC**: 1042 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `opencv-python-headless` (`cv2`), stdlib (`concurrent.futures`, `csv`, `json`, `zipfile`)  
**Proceso**: Ejecutable vía Opción 3 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Opera en dos pasadas sobre el árbol `<ORIGEN>/<LADO>/<ESTACION>/<AÑO>/` (aceptando tanto carpetas `<AÑO-MES>/*.jpg` como archivos `<AÑO-MES>.zip` leídos en memoria), con salida centralizada fuera de `Fotos` en `E:\Datos Presa Chanlud\Coordinometros\Resultados`.

```mermaid
flowchart TD
    A["Fotos sueltas (.jpg) o ZIP mensuales (.zip)"] --> B["Descubrimiento por estación (excluye tmp/inbox)"]
    B --> C["Caché incremental desde *_serie_completa.csv"]
    C --> D["Pasada 1: ProcessPoolExecutor + detector_cable_1d"]
    D --> E["Pasada 2 (Capa 1): calibrar_serie_temporal (W0 en [190,265] px, ventana 61)"]
    E --> F["CSV serie_completa + CSV anuales + resumen_estaciones.csv + calibracion_estaciones.json"]
    D -. modo anomalias/todas .-> G["Paneles JPEG en <AÑO-MES>/tmp/"]
    H["--fusionar-preprocesadas <dir>"] --> E
    I["--recalibrar-csv"] --> E
```

---

## Configuraciones / Variables de Entorno

- `ORIGEN_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Fotos`
- `SALIDA_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Resultados` (fuera de `Fotos`)
- `DIAMETRO_CABLE_MM = 2.0`: constante física del cable para escala `2.0 / w0_tramo_px`.
- Parámetros Capa 1 en `calibrar_serie_temporal()`: `w_min_fisico=190.0`, `w_max_fisico=265.0`, `ventana_w0=61`, `tol_ancho_px=18.0`.
- `posicion_mm` mantiene origen en `x = 0` (`x_unif * escala`); `desplazamiento_mm` se calcula relativo a `x_base_px` (`(x_unif - x_base_px) * escala`) para eliminar el brazo de palanca ante pequeñas variaciones de $W_0$.
- Flags CLI clave: `--origen`, `--salida`, `--estacion`, `--anio`, `--guardar-diag {ninguna,anomalias,todas}`, `--forzar`, `--workers`, `--tol-ancho`, `--fusionar-preprocesadas`, `--recalibrar-csv`.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `descubrir_estaciones()` | Indexa fotos `.jpg` y entradas dentro de `.zip` por `(lado, estacion)` excluyendo `tmp`, `inbox`, `Resultados` y `Data Analytics`. |
| `_procesar_item_worker()` | Worker multiproceso que ejecuta `detector_cable_1d` y guarda paneles en `tmp/` según `--guardar-diag`. |
| `calibrar_serie_temporal()` | Pasada 2 (Capa 1): estima `w0_tramo_px` con mediana móvil de 61 fotos `AMBOS` limpias dentro de `[190, 265] px`, desempata `alerta_ancho` contra las fotos `AMBOS` sanas más cercanas, proyecta `SOLO_IZQ`/`SOLO_DER` con `W0/2` y calcula `posicion_mm` y `desplazamiento_mm`. |
| `ejecutar_fusion_preprocesadas()` | Evalúa fotos de una carpeta preprocesada, actualiza filas rescatadas en `*_serie_completa.csv`, recalibra y regenera CSV anuales y `resumen_estaciones.csv`. |
| `ejecutar_recalibracion_csv()` | Modo rápido `--recalibrar-csv`: re-ejecuta únicamente la Pasada 2 sobre los `*_serie_completa.csv` existentes sin releer fotos ni ZIPs (~4.8 s para 10 estaciones). |

---

## Limitaciones Conocidas / TODOs

- Si se filtra `--anio`, solo actualiza los CSV de ese año y no sobreescribe `*_serie_completa.csv`.
- Los saltos físicos por mantenimiento/reencuadre y las brechas largas se compensan en la etapa posterior `nivelar_series_coordinometros.py` (Capa 2).
