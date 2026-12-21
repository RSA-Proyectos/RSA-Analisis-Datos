---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/detector_cable_1d.py
temas: [coordinometro, vision-artificial, deteccion-1d, opencv, numpy]
generado: 2026-12-21
---
# detector_cable_1d.py — Contexto para Agentes IA

> Motor 1D determinista y subpíxel para detectar los bordes y el centro del cable de péndulo invertido en fotografías de coordinómetros ópticos (600×300 px), inmune a bandas PWM, óxido, reflejos especulares y encuadres uniborde.

**Ruta**: `src/coordinometros/detector_cable_1d.py`  
**LOC**: 755 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `opencv-python-headless` (`cv2`)  
**Proceso**: Módulo reutilizable importado por `analizar_series_coordinometros.py`, `preprocesar_imagenes.py` y `test/coordinometros/test_detector_1d_muestras.py`.

---

## Arquitectura

Colapsa el problema óptico de 2D a 1D por mini-franjas horizontales, evitando las fallas de Canny/Hough 2D y sin requerir modelos de Deep Learning. Soporta lectura desde disco (`analizar_imagen`), desde bytes en memoria (`analizar_imagen_bytes`, para entradas de `.zip`) y desde arrays BGR (`analizar_imagen_array`).

```mermaid
flowchart TD
    A["Imagen BGR (disco / bytes ZIP / array)"] --> B["Descarte temprano (0 bytes, negra p95<12, quemada p05>240)"]
    B --> C["Selección de filas iluminadas (filtra bandas PWM)"]
    C --> D["Normalización relativa por fila + Perfil 1D global"]
    D --> E{"Contraste suficiente?"}
    E -- No --> X["INVALIDA (lente empañado / neblina)"]
    E -- Sí --> F["Mesetas de fondo izq/der + joroba especular + pico local con valle"]
    F --> G["Mini-franjas 12 filas + refinamiento parabólico subpíxel"]
    G --> H["Consenso RANSAC 1D acotado (|m| <= 0.06) proyectado a y=150"]
    H --> I["ResultadoDeteccion (AMBOS / SOLO_IZQ / SOLO_DER / INVALIDA)"]
```

---

## Configuraciones / Variables de Entorno

No depende de variables de entorno. Parámetros principales de `analizar_imagen_array()`:
- `ancho_nominal_px`: ancho calibrado opcional para proyectar `x_centro` en modo uniborde.
- `min_filas_validas = 18`: mínimo de filas iluminadas requeridas tras filtrar bandas PWM.
- `max_pendiente = 0.06`: pendiente máxima `|dx/dy|` permitida (rechaza *blooming* no vertical).
- `max_sigma_px = 4.5`: dispersión residual máxima permitida entre mini-franjas.
- Umbral de meseta de fondo por lado (`p_min + 0.30 * contraste_rel`) con `umbral_cruce` local independiente por lado (inmune a iluminación asimétrica).

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `ResultadoBorde` / `ResultadoDeteccion` | Dataclasses con coordenadas subpíxel (`x_izq`, `x_der`, `x_centro`, `ancho_px`), pendiente, `sigma_borde_px`, modo (`AMBOS`/`SOLO_IZQ`/`SOLO_DER`), motivo de rechazo y vectores de diagnóstico. |
| `analizar_imagen()` / `analizar_imagen_bytes()` / `analizar_imagen_array()` | Puntos de entrada unificados para disco Unicode, archivos dentro de `.zip` y buffers OpenCV. |
| `_localizar_borde_externo_global()` | Localiza la frontera externa fondo→cable distinguiendo reflejos metálicos (joroba especular y doble pico con valle) de rampas monótonas de desenfoque. |
| `_extraer_franjas_validas()` | Agrupa filas iluminadas en mini-franjas contiguas de 12 filas sin cruzar huecos negros de PWM. |
| `_ajustar_recta_robusta()` | Consenso determinista tipo RANSAC acotado (`|m| <= 0.06`, `tol = 3.0 px`) + refinamiento OLS sobre *inliers* evaluado en $y = 150$. |

---

## Limitaciones Conocidas / TODOs

- En imágenes completamente opacas por condensación densa (`contraste_rel < 0.16`) o con LED apagado (`p95 < 12`), rechaza correctamente la foto como `INVALIDA`; fotos opacas con señal tenue requieren preprocesamiento previo (ej. CLAHE).
- Pendiente portar una versión ligera compatible con Python 3.5.3 a `RSA-Coordinometro-Optico` junto con la sustitución de `GPIO.PWM(12, 100)` por `GPIO.output(12, GPIO.HIGH)`.
