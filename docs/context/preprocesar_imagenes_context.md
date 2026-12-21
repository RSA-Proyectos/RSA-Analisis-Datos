---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/preprocesar_imagenes.py
temas: [coordinometro, preprocesamiento, vision-artificial, clahe, entropia]
generado: 2026-12-21
---
# preprocesar_imagenes.py — Contexto para Agentes IA

> Herramienta de preprocesamiento de fotografías oscuras u opacas (estiramiento de contraste, logarítmica, gamma, CLAHE y modo adaptativo) con comparativa visual en mosaico 2×3, entropía de Shannon y evaluación directa con el detector 1D.

**Ruta**: `src/coordinometros/preprocesar_imagenes.py`  
**LOC**: 583 | **Lenguaje**: Python 3.11 | **Dependencias**: `numpy`, `opencv-python-headless` (`cv2`)  
**Proceso**: Ejecutable vía Opción 6 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Implementa 100 % en `numpy` + `cv2` dos modos no destructivos (nunca modifica fotos originales): `comparar` para auditar qué técnica rescata señal real sin inventar falsos bordes, y `lote` para procesar carpetas en paralelo evaluando el rescate con `detector_cable_1d`.

```mermaid
flowchart TD
    A["Imagen/Carpeta de entrada (ej. Fotos/tmp)"] --> B{"Modo"}
    B -- comparar --> C["Mosaico 2x3: Original, Estiramiento, Log, Gamma 0.4, CLAHE, Combinada"]
    C --> D["Entropía de Shannon + detector_cable_1d por celda -> reporte_comparativa.html"]
    B -- lote --> E["ProcessPoolExecutor + técnica elegida (auto/clahe/estiramiento/...)"]
    E --> F["Copias en tmp_preprocesadas/ + resumen_preprocesamiento.csv"]
```

---

## Configuraciones / Variables de Entorno

- `ORIGEN_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Fotos\tmp`
- `SALIDA_COMP_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Fotos\Data Analytics\Comparativa_Preproc`
- `SALIDA_LOTE_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Fotos\tmp_preprocesadas`
- Flags CLI: `--modo {comparar,lote}`, `--origen`, `--salida`, `--muestras`, `--tecnica {auto,estiramiento,log,gamma_bajo,gamma_alto,clahe,combinada}`, `--sin-evaluar`, `--workers`.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `calcular_entropia_shannon()` | Calcula la entropía en bits ($-\sum p \log_2 p$) sobre el histograma de 256 niveles. |
| `tec_estiramiento()` / `tec_logaritmica()` / `tec_gamma()` / `tec_clahe()` / `tec_combinada()` / `tec_auto()` | Transformaciones de mejora de contraste en escala de grises `uint8`. |
| `generar_mosaico_foto()` / `ejecutar_modo_comparar()` | Genera mosaicos 2×3 anotados con bordes 1D y reporte HTML para validar visualmente el rescate. |
| `ejecutar_modo_lote()` | Aplica una técnica en paralelo a una carpeta preservando estructura relativa y midiendo el rescate 1D en CSV. |

---

## Limitaciones Conocidas / TODOs

- En fotografías de condensación total o LED apagado (`p95 <= 3`), el estiramiento agresivo (`p02–p98`) puede amplificar viñeteo o ruido térmico de 1 bit generando falsos positivos; **`CLAHE (clip=2.5)`** demostró ser la técnica más segura para imágenes opacas con señal real.
- Si se ejecutan múltiples corridas en modo `lote` hacia la misma carpeta destino, `resumen_preprocesamiento.csv` refleja únicamente la última ejecución.
