# Resumen de Sesión: Detector 1D de Cable, Analizador por Lotes, Visualizador Offline y Rescate por Preprocesamiento

**Fecha**: 2026-12-21  
**Repositorio**: `RSA-Analisis-Datos`  
**Agente de IA**: Antigravity (Google DeepMind)  
**Usuario**: Milton Muñoz  

---

## 🎯 Objetivo de la Sesión

Diseñar, validar y desplegar en Windows 11 (`RSA-Analisis-Datos`) una suite completa de visión artificial 1D y análisis de series temporales en milímetros para los 10 coordinómetros ópticos de la Presa de Chanlud (112.024 fotografías históricas), resolviendo las limitaciones de Canny/Hough 2D y los modos reales de falla en galería (bandas PWM de *rolling shutter*, óxido en bordes, reflejos especulares, desenfoque y encuadres uniborde) sin recurrir a modelos pesados de Deep Learning.

---

## 📂 Estructura del Repositorio Implementada

```text
RSA-Analisis-Datos/
├── bin/
│   ├── run_coordinometros.bat                      # [Actualizado] Verifica numpy, cv2 y plotly en rsa_coordinometro
│   └── run_test_detector_1d.bat                    # [Nuevo] Launcher dedicado para prueba visual del detector 1D
├── docs/
│   ├── context/
│   │   ├── analizar_series_coordinometros_context.md # [Nuevo] Contexto técnico del analizador por lotes
│   │   ├── detector_cable_1d_context.md            # [Nuevo] Contexto técnico del motor de detección 1D
│   │   ├── diagnostico_visual_context.md           # [Nuevo] Contexto técnico del panel de diagnóstico
│   │   ├── limpiar_tmp_diagnostico_context.md      # [Nuevo] Contexto técnico del limpiador tmp/
│   │   ├── preprocesar_imagenes_context.md         # [Nuevo] Contexto técnico del preprocesador
│   │   └── visualizar_series_coordinometros_context.md # [Nuevo] Contexto técnico del visualizador Plotly
│   └── progress/
│       ├── 2026-12-17_contexto-agente.md
│       └── 2026-12-21_contexto-agente.md           # [Nuevo] Este documento de transición técnica
├── envs/
│   └── coordinometro/
│       └── environment.yml                         # [Actualizado] Añadidos numpy, opencv-python-headless y plotly
├── src/
│   └── coordinometros/
│       ├── analizar_series_coordinometros.py       # [Nuevo] Procesamiento paralelo/incremental + calibración W0 + fusión preproc
│       ├── detector_cable_1d.py                    # [Nuevo] Núcleo 1D por mini-franjas + RANSAC acotado + joroba especular
│       ├── diagnostico_visual.py                   # [Nuevo] Generador de paneles JPEG/PNG 600x460 px
│       ├── limpiar_tmp_diagnostico.py              # [Nuevo] Limpieza segura de carpetas tmp/ con dry-run
│       ├── main.py                                 # [Actualizado] Menú ampliado a 6 opciones
│       ├── preprocesar_imagenes.py                 # [Nuevo] Comparativa 2x3 + entropía + lote (CLAHE, estiramiento, log, gamma)
│       └── visualizar_series_coordinometros.py     # [Nuevo] Dashboard HTML 100% offline (Plotly WebGL)
└── test/
    └── coordinometros/
        └── test_detector_1d_muestras.py            # [Nuevo] Suite de auditoría visual + reporte HTML sobre muestras
```

---

## ⚙️ Configuración del Entorno Virtual (`rsa_coordinometro`)

- **Receta (`envs/coordinometro/environment.yml`):** `python=3.11`, `pip`, `numpy` (desde `conda-forge` con `nodefaults`) y `opencv-python-headless`, `plotly` vía `pip`.
- **Estrategia ligera y offline:** Se descartaron `scikit-image`, `matplotlib` y TensorFlow; tanto el cálculo de entropía de Shannon como las transformaciones de contraste y los paneles visuales se implementaron 100 % en `numpy` + `cv2`. El visualizador extrae una única copia local de `plotly.min.js` para operar 100 % offline.
- **Auto-sincronización en launchers:** `bin/run_coordinometros.bat` y `bin/run_test_detector_1d.bat` verifican `import numpy, cv2, plotly` y sincronizan automáticamente si falta alguna dependencia.

---

## 🛠️ Modificaciones de Código y Refactorización

1. **Diagnóstico físico de las 51 peores fotos (`Muestras`) y `detector_cable_1d.py`:**
   - Se identificó que las "barras horizontales" son artefactos de *rolling shutter* causados por `GPIO.PWM(12, 100)` en el LED del dispositivo.
   - Se implementó detección 1D en 4 etapas: descarte temprano (`0 bytes`, negra, sobreexpuesta), selección de filas iluminadas (inmune a >60 % de bandas negras PWM), detección de mesetas de fondo con umbral local independiente por lado, distinción de reflejos metálicos vs. desenfoque (condición de máximo local estricto separado por valle + detección de joroba especular), y ajuste subpíxel por mini-franjas (12 filas) con consenso RANSAC 1D acotado (`|m| <= 0.06`) proyectado a $y = 150$.
   - Validado con diff fila por fila sobre las 51 muestras (~24 ms/foto): corrigió desenfoque en `IZQ-N1-X` (jul 2022) y reflejo especular en `IZQ-N1-X_20241202_160010` sin alterar el resto de casos.
2. **Analizador por lotes (`analizar_series_coordinometros.py`):**
   - Procesamiento paralelo (`ProcessPoolExecutor`) e incremental sobre fotos `.jpg` sueltas y futuros `.zip` mensuales en memoria, con salida centralizada fuera de `Fotos` en `E:\Datos Presa Chanlud\Coordinometros\Resultados`.
   - Pasada 2 de calibración: estima `w0_tramo_px` por mediana móvil (31 fotos `AMBOS`), dispara/rescata `alerta_ancho` (`|W - W0| > 18 px`), proyecta unibordes (`SOLO_IZQ`/`SOLO_DER`) con `W0/2` y convierte a mm (`2.0 / W0`).
   - **Ejecución real sobre toda la presa (112.024 fotos en 10 estaciones):** **103.338 válidas (92.2 %)** — `95.346 AMBOS`, `7.992 UNIBORDE` rescatadas, `8.686 INVALIDAS`, y $W_0$ autocalibrado entre `207.9` y `234.1 px` en las 10 estaciones.
   - Añadido `--fusionar-preprocesadas <carpeta>` para inyectar mediciones rescatadas en los CSV (con trazabilidad `rescatada_preproc`) sin sobreescribir jamás las fotografías originales.
3. **Visualizador offline, limpiador `tmp/` y preprocesador (`visualizar_series_coordinometros.py`, `limpiar_tmp_diagnostico.py`, `preprocesar_imagenes.py`):**
   - Dashboard HTML offline (`index_coordinometros.html`) con gráficas WebGL sincronizadas de Desplazamiento [mm] (con media móvil 24 h) y Ancho [px] vs. `W0`.
   - Análisis de brechas temporales de las 8.686 fotos inválidas: solo 5 episodios concentraban las brechas largas (`≥ 7 días`). Mediante el Modo Comparativa (`preprocesar_imagenes.py`) se comprobó que `CLAHE (clip=2.5)` es la técnica más segura (rescata imágenes opacas con señal real sin inventar falsos bordes en condensación o LED apagado), logrando rescatar y fusionar **29 fotos** de `DER-N2-X` (`96.0 % → 96.4 %` válidas).

---

## 📋 Pasos Sugeridos para el Siguiente Agente

1. **Limpieza opcional de carpetas temporales en disco externo (`E:\`):**
   - Eliminar `E:\Datos Presa Chanlud\Coordinometros\Fotos\tmp` y `tmp_preprocesadas` (o usar la Opción 4 del menú para limpiar paneles `tmp/`), una vez auditadas las curvas finales en `Resultados\Graficas\index_coordinometros.html`.
2. **Actualización del dispositivo en campo (`RSA-Coordinometro-Optico`):**
   - Reemplazar `GPIO.PWM(12, 100)` por `GPIO.output(12, GPIO.HIGH)` (DC puro sin parpadeo) en `src/vision/imageDetected2.py` para eliminar de raíz las bandas horizontales de *rolling shutter*.
   - Actualizar el módulo de captura para guardar las imágenes directamente en `~/data/coordinometro/fotos/` con el estándar `<ESTACION>_YYYYMMDD_HHMMSS.jpg` y portar la versión ligera de `detector_cable_1d.py` compatible con Python 3.5.3.
3. **Postprocesado de series temporales por época (opcional en `RSA-Analisis-Datos`):**
   - Incorporar detección/segmentación de saltos por mantenimiento físico de cámaras (correlacionando escalones de `desplazamiento_mm` con cambios en `w0_tramo_px`) y comparación con niveles de embalse.
