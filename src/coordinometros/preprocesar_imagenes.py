#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Preprocesamiento de imágenes difíciles (muy oscuras u opacas de bajo contraste)
para coordinómetros ópticos de la RSA.

Basado en las técnicas de mejora de contraste (estiramiento de histograma,
transformación logarítmica, ajuste de potencia gamma, CLAHE y entropía de Shannon),
implementado 100% en numpy + OpenCV (cv2) sin dependencias adicionales.

Modos de operación:
  1. comparar : genera mosaicos visuales 2x3 (Original + 5 técnicas) con entropía
                y evaluación en vivo del detector 1D sobre 1 foto o 1 muestra por carpeta.
  2. lote     : aplica una técnica (o 'auto') a toda una carpeta guardando copias
                preprocesadas en una carpeta paralela (nunca modifica originales) y
                reportando cuántas fotos se rescatan con el detector 1D.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import html
import os
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np

RAIZ_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC_DIR = os.path.join(RAIZ_REPO, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from coordinometros.detector_cable_1d import (  # noqa: E402
    ResultadoDeteccion,
    _leer_imagen_unicode,
    analizar_imagen_array,
)
from coordinometros.diagnostico_visual import guardar_imagen_unicode  # noqa: E402

ORIGEN_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos\tmp"
SALIDA_COMP_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos\Data Analytics\Comparativa_Preproc"
SALIDA_LOTE_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos\tmp_preprocesadas"
EXTENSIONES_IMG = {".jpg", ".jpeg", ".png", ".bmp"}


# ---------------------------------------------------------------------------
# Técnicas de preprocesamiento (operan sobre imagen gris uint8 -> gris uint8)
# ---------------------------------------------------------------------------

def calcular_entropia_shannon(img_gris: np.ndarray) -> float:
    """Calcula la entropía de Shannon (bits) de una imagen en escala de grises uint8."""
    hist = np.bincount(img_gris.ravel(), minlength=256).astype(np.float64)
    total = hist.sum()
    if total <= 0:
        return 0.0
    p = hist[hist > 0] / total
    return float(-np.sum(p * np.log2(p)))


def tec_estiramiento(img_gris: np.ndarray, p_low: float = 2.0, p_high: float = 98.0) -> np.ndarray:
    """Estiramiento lineal de contraste (Contrast Stretching) por percentiles [p_low, p_high] -> [0, 255]."""
    lo, hi = np.percentile(img_gris, [p_low, p_high])
    if hi - lo < 1.0:
        return img_gris.copy()
    out = (img_gris.astype(np.float32) - lo) * (255.0 / (hi - lo))
    return np.clip(out, 0, 255).astype(np.uint8)


def tec_logaritmica(img_gris: np.ndarray) -> np.ndarray:
    """Transformación logarítmica c * log(1 + I) para realzar zonas oscuras."""
    img_f = img_gris.astype(np.float32)
    max_v = float(np.max(img_f))
    if max_v <= 0:
        return img_gris.copy()
    c = 255.0 / np.log1p(max_v)
    return np.clip(c * np.log1p(img_f), 0, 255).astype(np.uint8)


def tec_gamma(img_gris: np.ndarray, gamma: float = 0.4) -> np.ndarray:
    """Ajuste de potencia (corrección gamma): gamma < 1 aclara, gamma > 1 oscurece."""
    img_f = img_gris.astype(np.float32) / 255.0
    out = np.power(np.clip(img_f, 0.0, 1.0), gamma) * 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def tec_clahe(img_gris: np.ndarray, clip_limit: float = 2.5, tile: int = 8) -> np.ndarray:
    """Ecualización adaptativa del histograma con límite de contraste (CLAHE)."""
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(tile, tile))
    return clahe.apply(img_gris)


def tec_estiramiento_gamma_alto(img_gris: np.ndarray) -> np.ndarray:
    """Estiramiento lineal p02-p98 seguido de gamma=1.6 para reforzar el cable oscuro."""
    est = tec_estiramiento(img_gris, 2.0, 98.0)
    return tec_gamma(est, gamma=1.6)


def tec_combinada(img_gris: np.ndarray) -> np.ndarray:
    """
    Combinación adaptativa:
      - Si la imagen es muy oscura (p95 < 50): logarítmica + estiramiento p02-p98.
      - Si es opaca / bajo contraste: estiramiento p02-p98 + CLAHE suave (clip=2.0).
    """
    p95 = float(np.percentile(img_gris, 95))
    if p95 < 50.0:
        return tec_estiramiento(tec_logaritmica(img_gris), 2.0, 98.0)
    est = tec_estiramiento(img_gris, 2.0, 98.0)
    return tec_clahe(est, clip_limit=2.0, tile=8)


def tec_auto(img_gris: np.ndarray) -> Tuple[np.ndarray, str]:
    """Selecciona automáticamente la técnica más adecuada según el histograma."""
    p05, p95 = np.percentile(img_gris, [5, 95])
    if p95 <= 3.0:
        return img_gris.copy(), "sin_senal_negra"
    if p95 < 50.0:
        return tec_estiramiento(tec_logaritmica(img_gris), 2.0, 98.0), "log+estiramiento"
    if (p95 - p05) < 60.0:
        return tec_estiramiento(img_gris, 2.0, 98.0), "estiramiento"
    return tec_clahe(img_gris, clip_limit=2.5, tile=8), "clahe"


TECNICAS: Dict[str, Callable[[np.ndarray], np.ndarray]] = {
    "estiramiento": lambda g: tec_estiramiento(g, 2.0, 98.0),
    "log": tec_logaritmica,
    "gamma_bajo": lambda g: tec_gamma(g, 0.4),
    "gamma_alto": tec_estiramiento_gamma_alto,
    "clahe": lambda g: tec_clahe(g, 2.5, 8),
    "combinada": tec_combinada,
}


def aplicar_tecnica(img_gris: np.ndarray, nombre: str) -> Tuple[np.ndarray, str]:
    if nombre == "auto":
        return tec_auto(img_gris)
    fn = TECNICAS.get(nombre)
    if fn is None:
        raise ValueError(f"Técnica desconocida: {nombre}")
    return fn(img_gris), nombre


# ---------------------------------------------------------------------------
# Modo 1: Comparativa visual (mosaico 2x3 + evaluación detector 1D)
# ---------------------------------------------------------------------------

def _dibujar_celda_comparativa(
    img_gris: np.ndarray,
    titulo: str,
    res: ResultadoDeteccion,
    entropia: float,
) -> np.ndarray:
    """Dibuja una celda 480x290 px (imagen + bordes detectados + pie con métricas)."""
    img_bgr = cv2.cvtColor(img_gris, cv2.COLOR_GRAY2BGR)
    alto, ancho = img_bgr.shape[:2]
    y_centro = alto / 2.0

    def _linea_borde(borde, color):
        if borde is None:
            return
        x_top = int(round(borde.x_en_centro + borde.pendiente * (0 - y_centro)))
        x_bot = int(round(borde.x_en_centro + borde.pendiente * (alto - 1 - y_centro)))
        cv2.line(img_bgr, (x_top, 0), (x_bot, alto - 1), color, 2, cv2.LINE_AA)

    _linea_borde(res.borde_izq, (0, 255, 0))
    _linea_borde(res.borde_der, (255, 220, 0))
    if res.x_centro is not None:
        xc = int(round(res.x_centro))
        cv2.line(img_bgr, (xc, 0), (xc, alto - 1), (0, 255, 255), 1, cv2.LINE_AA)

    img_res = cv2.resize(img_bgr, (480, 240))

    # Pie de texto (50 px)
    pie = np.full((52, 480, 3), 24, dtype=np.uint8)
    color_estado = (60, 220, 90) if res.estado == "OK" else (80, 80, 240)
    if res.estado == "OK":
        s_w = f"W={res.ancho_px:.1f}px" if res.ancho_px is not None else f"x={res.x_izq or res.x_der:.1f}"
        s_sig = f"sig={res.sigma_borde_px:.2f}" if res.sigma_borde_px is not None else ""
        info_det = f"OK {res.modo} | {s_w} | {s_sig}"
    else:
        info_det = f"INVALIDA | {res.motivo_rechazo}"

    cv2.putText(
        pie,
        f"{titulo}   (H={entropia:.2f} bits)",
        (8, 20),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.50,
        (240, 240, 240),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        pie,
        info_det[:60],
        (8, 42),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.44,
        color_estado,
        1,
        cv2.LINE_AA,
    )

    celda = np.vstack([img_res, pie])
    cv2.rectangle(celda, (0, 0), (celda.shape[1] - 1, celda.shape[0] - 1), (70, 70, 70), 1)
    return celda


def generar_mosaico_foto(ruta_foto: str, ruta_salida_img: str) -> Optional[dict]:
    """Genera un mosaico 2x3 comparando Original vs 5 técnicas sobre una fotografía."""
    img_bgr = _leer_imagen_unicode(ruta_foto)
    if img_bgr is None:
        return None
    gris_orig = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)

    variantes = [
        ("1. Original", gris_orig),
        ("2. Estiramiento (p02-p98)", tec_estiramiento(gris_orig, 2.0, 98.0)),
        ("3. Logaritmica", tec_logaritmica(gris_orig)),
        ("4. Gamma bajo (0.4)", tec_gamma(gris_orig, 0.4)),
        ("5. CLAHE (clip=2.5)", tec_clahe(gris_orig, 2.5, 8)),
        ("6. Combinada (Est+CLAHE/Log)", tec_combinada(gris_orig)),
    ]

    celdas = []
    resultados_tec = {}
    for titulo, g_var in variantes:
        ent = calcular_entropia_shannon(g_var)
        bgr_var = cv2.cvtColor(g_var, cv2.COLOR_GRAY2BGR)
        res = analizar_imagen_array(bgr_var, ruta_virtual=ruta_foto)
        celdas.append(_dibujar_celda_comparativa(g_var, titulo, res, ent))
        resultados_tec[titulo] = (res.estado, res.modo, ent, res.ancho_px, res.sigma_borde_px)

    fila1 = np.hstack(celdas[:3])
    fila2 = np.hstack(celdas[3:])
    mosaico = np.vstack([fila1, fila2])
    guardar_imagen_unicode(ruta_salida_img, mosaico, calidad_jpg=85)

    p05, p50, p95 = np.percentile(gris_orig, [5, 50, 95])
    return {
        "archivo": os.path.basename(ruta_foto),
        "ruta": ruta_foto,
        "img_mosaico": os.path.basename(ruta_salida_img),
        "p05_p50_p95": f"{p05:.0f}/{p50:.0f}/{p95:.0f}",
        "resultados": resultados_tec,
    }


def recolectar_muestras_comparativa(origen: str, max_por_carpeta: int = 1) -> List[str]:
    """Si origen es un archivo, lo retorna; si es carpeta, toma N muestras representativas por subcarpeta."""
    if os.path.isfile(origen):
        return [origen]
    muestras: List[str] = []
    for root, dirs, files in os.walk(origen):
        dirs[:] = sorted(d for d in dirs if not d.startswith("_"))
        imgs = sorted(f for f in files if os.path.splitext(f)[1].lower() in EXTENSIONES_IMG)
        if not imgs:
            continue
        if max_por_carpeta == 1:
            # Tomar la foto central del bloque
            muestras.append(os.path.join(root, imgs[len(imgs) // 2]))
        else:
            idxs = np.linspace(0, len(imgs) - 1, min(max_por_carpeta, len(imgs)), dtype=int)
            for idx in sorted(set(idxs.tolist())):
                muestras.append(os.path.join(root, imgs[idx]))
    return muestras


def ejecutar_modo_comparar(origen: str, salida: str, max_por_carpeta: int = 1) -> int:
    muestras = recolectar_muestras_comparativa(origen, max_por_carpeta=max_por_carpeta)
    if not muestras:
        print(f"[AVISO] No se encontraron imágenes en: {origen}")
        return 0

    os.makedirs(salida, exist_ok=True)
    print("============================================================")
    print("  COMPARATIVA DE PREPROCESAMIENTO + DETECTOR 1D (RSA)")
    print("============================================================")
    print(f"Origen   : {origen}")
    print(f"Salida   : {salida}")
    print(f"Muestras : {len(muestras)}\n")

    tarjetas = []
    for fp in muestras:
        rel_dir = os.path.relpath(os.path.dirname(fp), origen) if os.path.isdir(origen) else ""
        prefijo = rel_dir.replace(os.sep, "_").strip("._")
        base_fn = os.path.splitext(os.path.basename(fp))[0]
        nombre_out = f"{prefijo}_{base_fn}_comp.jpg" if prefijo else f"{base_fn}_comp.jpg"
        ruta_out = os.path.join(salida, nombre_out)

        info = generar_mosaico_foto(fp, ruta_out)
        if info is None:
            print(f"  [OMITIDA] {os.path.basename(fp)} (archivo vacío o corrupto)")
            continue

        ok_tecs = [k.split(".")[1].strip() for k, v in info["resultados"].items() if v[0] == "OK"]
        resumen_ok = ", ".join(ok_tecs) if ok_tecs else "NINGUNA (irrecuperable)"
        print(f"  {info['archivo']:<32} | p05/50/95={info['p05_p50_p95']:<11} | OK en: {resumen_ok}")

        tarjetas.append(
            f"""
            <div class="card">
              <div class="head">
                <strong>{html.escape(rel_dir or '.')} / {html.escape(info['archivo'])}</strong>
                <span>p05/p50/p95: {html.escape(info['p05_p50_p95'])} &nbsp;|&nbsp; OK en: <b>{html.escape(resumen_ok)}</b></span>
              </div>
              <img src="{html.escape(info['img_mosaico'])}" loading="lazy">
            </div>
            """
        )

    ruta_html = os.path.join(salida, "reporte_comparativa.html")
    doc = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Comparativa de Preprocesamiento — Coordinómetros RSA</title>
<style>
  body {{ font-family: Segoe UI, Arial, sans-serif; background: #11161d; color: #e5e7eb; margin: 0; padding: 20px; }}
  h1 {{ margin: 0 0 6px 0; font-size: 20px; }}
  .meta {{ color: #9ca3af; font-size: 13px; margin-bottom: 18px; }}
  .card {{ background: #1c222b; border: 1px solid #303948; border-radius: 8px; margin-bottom: 20px; overflow: hidden; }}
  .head {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 10px 14px; background: #232a36; font-size: 13px; }}
  .card img {{ width: 100%; max-width: 1440px; display: block; margin: 0 auto; }}
</style>
</head>
<body>
  <h1>Comparativa de Preprocesamiento + Detector 1D — Coordinómetros RSA</h1>
  <div class="meta">Origen: {html.escape(origen)} &nbsp;|&nbsp; Muestras evaluadas: {len(tarjetas)}</div>
  {''.join(tarjetas)}
</body>
</html>
"""
    with open(ruta_html, "w", encoding="utf-8") as f:
        f.write(doc)

    print(f"\n[OK] Reporte HTML generado: {ruta_html}")
    return 0


# ---------------------------------------------------------------------------
# Modo 2: Procesamiento por lotes con evaluación de rescate
# ---------------------------------------------------------------------------

def _worker_lote(args: Tuple[str, str, str, bool]) -> dict:
    src, dst, tecnica, evaluar_1d = args
    img_bgr = _leer_imagen_unicode(src)
    if img_bgr is None:
        return {
            "archivo": os.path.basename(src),
            "ruta_rel": "",
            "tecnica_aplicada": "error_lectura",
            "entropia_antes": "",
            "entropia_despues": "",
            "estado_1d": "INVALIDA",
            "modo_1d": "NINGUNO",
            "ancho_px": "",
            "sigma_px": "",
            "motivo": "archivo_vacio_o_corrupto",
        }

    gris = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    ent_antes = calcular_entropia_shannon(gris)
    gris_out, tec_usada = aplicar_tecnica(gris, tecnica)
    ent_desp = calcular_entropia_shannon(gris_out)

    bgr_out = cv2.cvtColor(gris_out, cv2.COLOR_GRAY2BGR)
    guardar_imagen_unicode(dst, bgr_out, calidad_jpg=92)

    estado_1d = ""
    modo_1d = ""
    ancho_s = ""
    sig_s = ""
    motivo = ""
    if evaluar_1d:
        res = analizar_imagen_array(bgr_out, ruta_virtual=dst)
        estado_1d = res.estado
        modo_1d = res.modo
        ancho_s = f"{res.ancho_px:.2f}" if res.ancho_px is not None else ""
        sig_s = f"{res.sigma_borde_px:.2f}" if res.sigma_borde_px is not None else ""
        motivo = res.motivo_rechazo

    return {
        "archivo": os.path.basename(src),
        "ruta_rel": "",
        "tecnica_aplicada": tec_usada,
        "entropia_antes": f"{ent_antes:.3f}",
        "entropia_despues": f"{ent_desp:.3f}",
        "estado_1d": estado_1d,
        "modo_1d": modo_1d,
        "ancho_px": ancho_s,
        "sigma_px": sig_s,
        "motivo": motivo,
    }


def ejecutar_modo_lote(
    origen: str,
    salida: str,
    tecnica: str,
    evaluar_1d: bool = True,
    workers: int = 8,
) -> int:
    tareas: List[Tuple[str, str, str, bool]] = []
    rels: List[str] = []

    for root, dirs, files in os.walk(origen):
        dirs[:] = sorted(dirs)
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in EXTENSIONES_IMG:
                src = os.path.join(root, fn)
                rel = os.path.relpath(src, origen)
                dst = os.path.join(salida, rel)
                tareas.append((src, dst, tecnica, evaluar_1d))
                rels.append(rel)

    if not tareas:
        print(f"[AVISO] No se encontraron imágenes en: {origen}")
        return 0

    os.makedirs(salida, exist_ok=True)
    print("============================================================")
    print("  PREPROCESAMIENTO POR LOTES — COORDINÓMETROS RSA")
    print("============================================================")
    print(f"Origen   : {origen}")
    print(f"Salida   : {salida}")
    print(f"Técnica  : {tecnica} | Evaluar 1D: {evaluar_1d} | Imágenes: {len(tareas)}\n")

    t0 = time.perf_counter()
    filas: List[dict] = []
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        for k, (fila, rel) in enumerate(zip(pool.map(_worker_lote, tareas, chunksize=16), rels), start=1):
            fila["ruta_rel"] = rel
            filas.append(fila)
            if k % 200 == 0 or k == len(tareas):
                print(f"  -> {k}/{len(tareas)} procesadas...", end="\r", flush=True)
    print()

    ruta_csv = os.path.join(salida, "resumen_preprocesamiento.csv")
    campos = [
        "ruta_rel",
        "archivo",
        "tecnica_aplicada",
        "entropia_antes",
        "entropia_despues",
        "estado_1d",
        "modo_1d",
        "ancho_px",
        "sigma_px",
        "motivo",
    ]
    with open(ruta_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(filas)

    dt = time.perf_counter() - t0
    print("\n============================================================")
    print(f"  LOTE COMPLETADO en {dt:.1f} s ({len(filas)} imágenes)")
    if evaluar_1d:
        n_ok = sum(1 for r in filas if r["estado_1d"] == "OK")
        n_amb = sum(1 for r in filas if r["estado_1d"] == "OK" and r["modo_1d"] == "AMBOS")
        n_uni = n_ok - n_amb
        n_inv = len(filas) - n_ok
        print(f"  Rescatadas 1D : {n_ok} ({100.0 * n_ok / len(filas):.1f}%) [AMBOS={n_amb}, UNIBORDE={n_uni}]")
        print(f"  Siguen invál. : {n_inv}")
    print(f"  Resumen CSV   : {ruta_csv}")
    print("============================================================")
    return 0


# ---------------------------------------------------------------------------
# Asistente interactivo y CLI
# ---------------------------------------------------------------------------

def asistente_interactivo() -> argparse.Namespace:
    print("============================================================")
    print("  PREPROCESAMIENTO DE IMÁGENES DIFÍCILES — RSA")
    print("============================================================\n")
    print("Seleccione modo de operación:")
    print("  1. Comparativa visual (mosaico 2x3 + entropía + detector 1D) [Recomendado]")
    print("  2. Procesamiento por lotes (aplicar técnica a una carpeta)")
    op_modo = input("Modo [1]: ").strip() or "1"
    modo = "lote" if op_modo == "2" else "comparar"

    origen = input(f"\nArchivo o carpeta de origen [{ORIGEN_DEFECTO}]: ").strip().strip('"') or ORIGEN_DEFECTO

    if modo == "comparar":
        salida = (
            input(f"Carpeta de salida para mosaicos/HTML [{SALIDA_COMP_DEFECTO}]: ").strip().strip('"')
            or SALIDA_COMP_DEFECTO
        )
        m_str = input("Muestras representativas por subcarpeta [1]: ").strip()
        max_m = int(m_str) if m_str.isdigit() and int(m_str) > 0 else 1
        return argparse.Namespace(
            modo="comparar",
            origen=origen,
            salida=salida,
            muestras=max_m,
            tecnica="auto",
            sin_evaluar=False,
            workers=min(os.cpu_count() or 4, 8),
        )

    salida = (
        input(f"Carpeta de salida (copias preprocesadas) [{SALIDA_LOTE_DEFECTO}]: ").strip().strip('"')
        or SALIDA_LOTE_DEFECTO
    )
    print("\nSeleccione técnica de preprocesamiento:")
    print("  1. auto         (log+estiramiento en oscuras, estiramiento en opacas) [Recomendado]")
    print("  2. estiramiento (Contrast Stretching p02-p98)")
    print("  3. log          (Transformación logarítmica)")
    print("  4. gamma_bajo   (Ajuste de potencia gamma = 0.4)")
    print("  5. gamma_alto   (Estiramiento + gamma = 1.6)")
    print("  6. clahe        (Ecualización adaptativa CLAHE)")
    print("  7. combinada    (Estiramiento + CLAHE / Log + Estiramiento)")
    op_t = input("Técnica [1]: ").strip() or "1"
    mapa_t = {
        "1": "auto",
        "2": "estiramiento",
        "3": "log",
        "4": "gamma_bajo",
        "5": "gamma_alto",
        "6": "clahe",
        "7": "combinada",
    }
    tecnica = mapa_t.get(op_t, "auto")
    ev_in = input("¿Evaluar rescate con detector 1D en el lote? (S/n) [S]: ").strip().lower()
    sin_evaluar = ev_in in {"n", "no"}

    return argparse.Namespace(
        modo="lote",
        origen=origen,
        salida=salida,
        muestras=1,
        tecnica=tecnica,
        sin_evaluar=sin_evaluar,
        workers=min(os.cpu_count() or 4, 8),
    )


def main() -> int:
    if len(sys.argv) == 1:
        args = asistente_interactivo()
    else:
        parser = argparse.ArgumentParser(
            description="Preprocesamiento de fotos oscuras u opacas (comparativa visual o lote)."
        )
        parser.add_argument("--modo", choices=["comparar", "lote"], default="comparar")
        parser.add_argument("--origen", default=ORIGEN_DEFECTO, help="Archivo o carpeta de entrada.")
        parser.add_argument("--salida", default=None, help="Carpeta de salida.")
        parser.add_argument("--muestras", type=int, default=1, help="Muestras por subcarpeta en modo comparar.")
        parser.add_argument(
            "--tecnica",
            choices=["auto", "estiramiento", "log", "gamma_bajo", "gamma_alto", "clahe", "combinada"],
            default="auto",
            help="Técnica para modo lote.",
        )
        parser.add_argument("--sin-evaluar", action="store_true", help="No ejecutar detector 1D en modo lote.")
        parser.add_argument("--workers", type=int, default=min(os.cpu_count() or 4, 8))
        args = parser.parse_args()
        if not args.salida:
            args.salida = SALIDA_COMP_DEFECTO if args.modo == "comparar" else SALIDA_LOTE_DEFECTO

    if not os.path.exists(args.origen):
        print(f"[ERROR] No existe la ruta de origen: {args.origen}")
        return 1

    if args.modo == "comparar":
        return ejecutar_modo_comparar(args.origen, args.salida, max_por_carpeta=args.muestras)
    return ejecutar_modo_lote(
        args.origen,
        args.salida,
        tecnica=args.tecnica,
        evaluar_1d=not args.sin_evaluar,
        workers=args.workers,
    )


if __name__ == "__main__":
    sys.exit(main())
