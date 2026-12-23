# Resumen de Sesión: Diagnóstico de Saltos, Calibraciones, Nivelación HS con Embalse y Entrega para Ingeniería Civil

**Fecha**: 2026-12-22 (continuación 2026-12-23)  
**Repositorio**: `RSA-Analisis-Datos`  
**Agente de IA**: Antigravity  
**Usuario**: Milton  

---

## 🎯 Objetivo de la Sesión
Diagnosticar los saltos abruptos presentes en las series temporales consolidadas de los 10 coordinómetros de la Presa Chanlud, extraer y estandarizar la evidencia histórica de la carpeta `Calibraciones\`, implementar la estabilización óptica de escala (Capa 1), construir la nivelación de épocas con niveles de embalse (Capa 2) y generar una entrega autocontenida offline con promedios diarios para Ingeniería Civil.

---

## 📂 Estructura del Repositorio y Salidas Implementadas

```text
RSA-Analisis-Datos/
├── src/coordinometros/
│   ├── analizar_series_coordinometros.py   # Capa 1: W0 en [190,265] px, ventana 61, --recalibrar-csv
│   ├── nivelar_series_coordinometros.py    # NUEVO (Capa 2): MEDIANA_24H + HS_EMBALSE Huber + eventos CSV
│   ├── visualizar_series_coordinometros.py # Capa 3: serie nivelada + embalse + marcas + crudo opcional
│   ├── exportar_entrega_ingenieria.py      # NUEVO: CSV diarios (Orig/C1/C2) + index_ingenieria.html
│   └── main.py                             # Menú actualizado con Opciones 7 y 8
└── docs/
    ├── context/
    │   ├── analizar_series_coordinometros_context.md
    │   ├── nivelar_series_coordinometros_context.md
    │   ├── visualizar_series_coordinometros_context.md
    │   └── exportar_entrega_ingenieria_context.md
    └── progress/
        └── 2026-12-22_contexto-agente.md

E:\Datos Presa Chanlud\Coordinometros\
├── Calibraciones/
│   ├── registro_calibraciones_detalle.csv
│   ├── referencia_calibracion_estaciones.json
│   ├── PROTOCOLO_Y_BLUEPRINT_CALIBRACION.md
│   └── diagnostico_bordes/                 # 23 paneles 600x460 px
└── Resultados/
    ├── eventos_mantenimiento.csv           # 36 eventos auditables/editables
    ├── modelo_hs_estaciones.csv            # Parámetros HS por estación
    ├── Graficas/index_coordinometros.html  # Dashboard técnico (3 subgráficos)
    └── Entrega_Ingenieria/                 # Entregable autocontenido offline para Ingeniería Civil
        ├── LEEME_INGENIERIA.md
        ├── Datos/                          # 10 *_diario.csv + consolidado_diario_coordinometros.csv
        └── Graficas/index_ingenieria.html  # Selector Original/C1/C2/Comparar + embalse
```

---

## ⚙️ Configuración del Entorno Virtual (`rsa_coordinometro`)
- **Intérprete**: Python 3.11 vía micromamba (`rsa_coordinometro`).
- **Dependencias**: Sin nuevas dependencias externas; se reutilizaron `numpy`, `opencv-python-headless` y `plotly` (exportación 100 % offline con `plotly.min.js`).
- **Comandos de ejecución**:
  - `python -m coordinometros.analizar_series_coordinometros --recalibrar-csv`
  - `python -m coordinometros.nivelar_series_coordinometros --regenerar-eventos`
  - `python -m coordinometros.visualizar_series_coordinometros --no-abrir`
  - `python -m coordinometros.exportar_entrega_ingenieria --no-abrir`

---

## 🛠️ Modificaciones de Código y Hallazgos Clave
1. **Diagnóstico inicial (85 saltos > 0.35 mm)**: Se demostró que el ruido 2 h base es apenas `5–10 µm` y que ~63 % de los saltos eran falsos escalones ópticos reversibles por deriva de `w0_tramo_px` durante degradaciones de varios días (ej. `W≈65 px` en `DER-N2-X` y `W≈172 px` en `IZQ-N1-X`).
2. **Auditoría de `Calibraciones\`**: Se extrajeron las estampas azules reales al segundo de las 23 imágenes, confirmando la campaña del `2023-12-20` (10:22–14:02). Se infirió mediante los CSV que `IZQ-N2-X/Y` sí se recentraron el `2023-12-20` (12:00–14:00) y que sus fotos `_F` del `2024-03-12` fueron capturas remotas de verificación sin intervención mecánica.
3. **Capa 1 (`analizar_series_coordinometros.py`)**: Banda física `[190, 265] px`, ventana móvil `61`, desempate de `alerta_ancho` contra tramos `AMBOS` sanos, `posicion_mm` manteniendo origen `x=0` y `desplazamiento_mm` relativo a `x_base_px`. Los saltos > 0.35 mm bajaron de **85 → 31** (y `DER-N2-X` pasó de `9.68 → 2.08 mm`).
4. **Capa 2 (`nivelar_series_coordinometros.py`)**: Integración con `Niveles Chanlud 2019-2026.csv` (`50,639` registros horarios), filtro `OPTICA_SEVERA` (`W ∉ [120, 280] px`), filtro de estabilidad `MAD <= 0.25 mm` en auto-detección de eventos (`36` eventos), compensación `MEDIANA_24H` + regresión conjunta robusta Huber `HS_EMBALSE`.
5. **Capa 3 y Entrega Ingeniería Civil**:
   - `visualizar_series_coordinometros.py` actualizado con 3 subgráficos sincronizados y traza cruda opcional.
   - `exportar_entrega_ingenieria.py` creado y ajustado visualmente (orden `Original → Capa 1 → Capa 2 → Comparar las 3` y separación vertical limpia del selector `3M | 6M | 1A | Todo`).

---

## 📋 Pasos Sugeridos para el Siguiente Agente
1. Revisar con el ingeniero civil los resultados diarios en `Resultados\Entrega_Ingenieria\Graficas\index_ingenieria.html`, poniendo atención particular al tramo uniborde ruidoso de `IZQ-N1-X` previo al `2023-12-20` (si conviene ajustar o ignorar algún evento en `eventos_mantenimiento.csv`).
2. Implementar el script estandarizado `src/coordinometros/procesar_calibracion.py` siguiendo el blueprint guardado en `E:\Datos Presa Chanlud\Coordinometros\Calibraciones\PROTOCOLO_Y_BLUEPRINT_CALIBRACION.md` (con modo campaña completa y `--verificar-foto` para uso en campo/Raspberry Pi).
3. Evaluar correlación de signo de cada eje (`X`/`Y`) frente a `nivel_embalse_m` (especialmente verificar `DER-N2-X` por la referencia `DER-N2-X_ejeinvertido.jpg`).
