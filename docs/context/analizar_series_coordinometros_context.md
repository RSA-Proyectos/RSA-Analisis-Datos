---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/analizar_series_coordinometros.py
temas: [coordinometro, series-temporales, procesamiento-lotes, calibracion, csv]
generado: 2026-12-21
---
# analizar_series_coordinometros.py — Contexto para Agentes IA

> Analizador por lotes paralelo e incremental que extrae series temporales de desplazamiento en milímetros por estación, calibra el ancho nominal $W_0$ por tramo, valida anomalías de ancho y permite fusionar mediciones rescatadas desde imágenes preprocesadas.

**Ruta**: `src/coordinometros/analizar_series_coordinometros.py`  
**LOC**: 850 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `opencv-python-headless` (`cv2`), stdlib (`concurrent.futures`, `csv`, `json`, `zipfile`)  
**Proceso**: Ejecutable vía Opción 3 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Opera en dos pasadas sobre el árbol `<ORIGEN>/<LADO>/<ESTACION>/<AÑO>/` (aceptando tanto carpetas `<AÑO-MES>/*.jpg` como archivos `<AÑO-MES>.zip` leídos en memoria), con salida centralizada fuera de `Fotos` en `E:\Datos Presa Chanlud\Coordinometros\Resultados`.

```mermaid
flowchart TD
    A["Fotos sueltas (.jpg) o ZIP mensuales (.zip)"] --> B["Descubrimiento por estación (excluye tmp/inbox)"]
    B --> C["Caché incremental desde *_serie_completa.csv"]
    C --> D["Pasada 1: ProcessPoolExecutor + detector_cable_1d"]
    D --> E["Pasada 2: calibrar_serie_temporal (W0 móvil + alerta_ancho + uniborde -> mm)"]
    E --> F["CSV serie_completa + CSV anuales + resumen_estaciones.csv + calibracion_estaciones.json"]
    D -. modo anomalias/todas .-> G["Paneles JPEG en <AÑO-MES>/tmp/"]
    H["--fusionar-preprocesadas <dir>"] --> E
```

---

## Configuraciones / Variables de Entorno

- `ORIGEN_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Fotos`
- `SALIDA_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Resultados` (fuera de `Fotos`)
- `DIAMETRO_CABLE_MM = 2.0`: constante física del cable de acero para escala `2.0 / w0_tramo_px`.
- `calibracion_estaciones.json`: almacena `w0_autodetectado_px` y permite fijar manualmente `w0_fijo_px` para estaciones 100 % uniborde.
- Flags CLI clave: `--origen`, `--salida`, `--estacion`, `--anio`, `--guardar-diag {ninguna,anomalias,todas}`, `--forzar`, `--workers`, `--tol-ancho`, `--fusionar-preprocesadas`.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `descubrir_estaciones()` | Indexa fotos `.jpg` y entradas dentro de `.zip` por `(lado, estacion)` excluyendo `tmp`, `inbox`, `Resultados` y `Data Analytics`. |
| `_procesar_item_worker()` | Worker multiproceso que ejecuta `detector_cable_1d` y guarda paneles en `tmp/` según `--guardar-diag`. |
| `calibrar_serie_temporal()` | Pasada 2: estima `w0_tramo_px` con mediana móvil centrada (31 fotos `AMBOS` limpias), detecta `alerta_ancho` (`|W - W0| > 18 px`), proyecta `SOLO_IZQ`/`SOLO_DER` con `W0/2` y calcula `posicion_mm` y `desplazamiento_mm`. |
| `ejecutar_fusion_preprocesadas()` | Evalúa fotos de una carpeta preprocesada, actualiza filas rescatadas en `*_serie_completa.csv` (trazadas como `rescatada_preproc`), recalibra y regenera CSV anuales y `resumen_estaciones.csv`. |

---

## Limitaciones Conocidas / TODOs

- Si se filtra `--anio`, solo actualiza los CSV de ese año y no sobreescribe `*_serie_completa.csv`.
- Cuando ocurren cambios físicos de mantenimiento/reubicación de cámara, `desplazamiento_mm` conserva un escalón entre épocas (visible junto al salto en `w0_tramo_px`); una futura etapa de postprocesado puede segmentar por época.
