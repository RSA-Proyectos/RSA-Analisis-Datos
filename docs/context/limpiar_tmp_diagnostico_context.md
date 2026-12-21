---
proyecto: RSA-Analisis-Datos
tipo: contexto_tecnico
archivo: src/coordinometros/limpiar_tmp_diagnostico.py
temas: [coordinometro, mantenimiento, almacenamiento, tmp]
generado: 2026-12-21
---
# limpiar_tmp_diagnostico.py — Contexto para Agentes IA

> Utilidad segura con vista previa (`dry-run`) para eliminar paneles de diagnóstico (`*_diag.jpg`/`*_diag.png`) y carpetas `tmp/`/`*_tmp/` vacías sin afectar fotografías originales.

**Ruta**: `src/coordinometros/limpiar_tmp_diagnostico.py`  
**LOC**: 152 | **Lenguaje**: Python 3.11 | **Dependencias**: stdlib (`argparse`, `os`, `sys`)  
**Proceso**: Ejecutable vía Opción 4 de `src/coordinometros/main.py` (`bin/run_coordinometros.bat`) o directo por CLI.

---

## Arquitectura

Recorre recursivamente el directorio raíz localizando únicamente carpetas llamadas `tmp` o terminadas en `_tmp`, contabiliza archivos y espacio a liberar, y exige confirmación interactiva o `--ejecutar` en CLI antes de borrar.

```mermaid
flowchart LR
    A["escanear_tmp(origen)"] --> B["Conteo carpetas, archivos y MB"]
    B --> C{"Confirmación / --ejecutar?"}
    C -- No --> D["Dry-run seguro (0 borrados)"]
    C -- Sí --> E["ejecutar_limpieza() + rmdir si vacía"]
```

---

## Configuraciones / Variables de Entorno

- `ORIGEN_DEFECTO`: `E:\Datos Presa Chanlud\Coordinometros\Fotos`
- `SUFIJOS_DIAG`: `("_diag.jpg", "_diag.jpeg", "_diag.png")`
- Flags CLI: `--origen`, `--todo-tmp` (incluye residuos antiguos dentro de `tmp/`), `--ejecutar`.

---

## Componentes / Funciones / Servicios Clave

| Elemento | Descripción |
|----------|-------------|
| `escanear_tmp()` | Localiza carpetas `tmp` / `*_tmp` y filtra archivos objetivo calculando tamaño total en bytes. |
| `ejecutar_limpieza()` | Elimina los archivos filtrados y remueve carpetas `tmp` únicamente si quedan vacías. |
| `asistente_interactivo()` | Flujo guiado con confirmación explícita `(s/N)` cuando se ejecuta sin argumentos desde el menú. |

---

## Limitaciones Conocidas / TODOs

- No borra archivos fuera de carpetas `tmp` / `*_tmp` como salvaguarda permanente contra pérdida de originales.
