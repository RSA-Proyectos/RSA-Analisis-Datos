---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/diagnostico_visual.py
temas: [coordinometro, diagnostico, opencv, visualizacion]
generado: 2026-12-21
---
# diagnostico_visual.py — Contexto para Agentes IA

> Generador compartido de paneles visuales de diagnóstico (600×460 px) para auditar los bordes, inliers/outliers, filas iluminadas y perfil 1D del detector de cable.

**Ruta**: `src/coordinometros/diagnostico_visual.py`  
**LOC**: 154 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `opencv-python-headless` (`cv2`)  
**Proceso**: Módulo auxiliar importado por `analizar_series_coordinometros.py` y `preprocesar_imagenes.py`.

---

## Arquitectura

Toma un objeto `ResultadoDeteccion` y la imagen BGR original (en memoria o desde disco) para componer una imagen apilada verticalmente: arriba la fotografía con anotaciones geométricas y abajo el gráfico del perfil 1D normalizado más las métricas clave.

```mermaid
flowchart LR
    A["ResultadoDeteccion + Imagen BGR"] --> B["Panel Superior 600x300 (PWM + bordes + inliers/outliers)"]
    A --> C["Panel Inferior 600x160 (Perfil 1D + métricas)"]
    B --> D["vstack 600x460"]
    C --> D
    D --> E["guardar_imagen_unicode (JPG/PNG)"]
```

---

## Configuraciones / Variables de Entorno

- `calidad_jpg = 82` por defecto en `guardar_imagen_unicode()` (~35 KB por panel para minimizar I/O en discos USB).
- Usa `cv2.imencode()` + `.tofile()` para soportar rutas con tildes y espacios en Windows 11.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `generar_panel_diagnostico()` | Compone el panel 600×460 px con barra lateral verde/roja de filas iluminadas, líneas de borde (verde izq, cian der, amarilla centro), puntos inliers/outliers, badge de estado y perfil 1D. |
| `guardar_imagen_unicode()` | Crea directorios padre automáticamente y guarda imágenes JPEG/PNG de forma segura en rutas Unicode de Windows. |

---

## Limitaciones Conocidas / TODOs

- Redimensiona automáticamente a `600×300` si recibe una captura con distinta resolución para mantener proporciones del panel inferior.
