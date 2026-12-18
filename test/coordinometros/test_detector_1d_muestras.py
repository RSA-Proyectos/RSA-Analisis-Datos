#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prueba visual y cuantitativa del detector 1D de cable sobre fotografías de muestra.

Genera en la carpeta de salida:
  - resumen_deteccion_1d.csv : métricas y coordenadas por fotografía.
  - imagenes/<archivo>_diag.png : imagen original con bordes detectados, inliers/outliers,
    filas iluminadas y perfil 1D normalizado.
  - reporte_diagnostico.html : galería interactiva filtrable por estado/modo/estación.
"""

import argparse
import csv
import html
import os
import sys
import time
from typing import List, Optional

import cv2
import numpy as np

# Permitir importar desde src/coordinometros ejecutando desde cualquier directorio
RAIZ_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC_DIR = os.path.join(RAIZ_REPO, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from coordinometros.detector_cable_1d import (  # noqa: E402
    ResultadoDeteccion,
    _leer_imagen_unicode,
    analizar_imagen,
)

ORIGEN_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos\Data Analytics\Muestras"
SALIDA_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos\Data Analytics\Diagnostico_1D"
EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".bmp"}


def _guardar_imagen_unicode(ruta: str, img: np.ndarray) -> bool:
    """Guarda una imagen soportando rutas Unicode en Windows."""
    ext = os.path.splitext(ruta)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        return False
    buf.tofile(ruta)
    return True


def _extraer_estacion(ruta: str, raiz: str) -> str:
    rel = os.path.relpath(ruta, raiz)
    partes = rel.split(os.sep)
    if len(partes) >= 2:
        return partes[0]
    nombre = os.path.basename(ruta)
    return nombre.split("_")[0] if "_" in nombre else "SIN_ESTACION"


def generar_panel_diagnostico(res: ResultadoDeteccion) -> np.ndarray:
    """
    Construye un panel visual de 600x460 px:
      - Superior (600x300): fotografía original con:
          * Barra verde/roja en margen izquierdo indicando filas iluminadas vs descartadas (PWM).
          * Puntos por franja: verde = inlier, rojo = outlier (óxido/partícula).
          * Línea sólida verde (borde izq), cian (borde der), amarilla punteada (centro).
      - Inferior (600x160): perfil 1D normalizado, gradiente y resumen textual.
    """
    img = _leer_imagen_unicode(res.ruta)
    if img is None:
        img = np.zeros((300, 600, 3), dtype=np.uint8)
        cv2.putText(
            img,
            "ARCHIVO VACIO O CORRUPTO (0 bytes)",
            (70, 155),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.75,
            (0, 0, 255),
            2,
            cv2.LINE_AA,
        )
    else:
        if img.shape[0] != 300 or img.shape[1] != 600:
            img = cv2.resize(img, (600, 300))

    canvas_top = img.copy()
    alto, ancho = canvas_top.shape[:2]
    y_centro = alto / 2.0

    # 1. Barra de filas iluminadas en el margen izquierdo (6 px)
    if res.mascara_filas is not None and len(res.mascara_filas) == alto:
        for y in range(alto):
            color = (0, 200, 0) if res.mascara_filas[y] else (0, 0, 180)
            canvas_top[y, 0:5] = color

    # 2. Dibujar bordes detectados y puntos de mini-franjas
    def _dibujar_borde(borde, color_linea):
        if borde is None:
            return
        x_top = int(round(borde.x_en_centro + borde.pendiente * (0 - y_centro)))
        x_bot = int(round(borde.x_en_centro + borde.pendiente * (alto - 1 - y_centro)))
        cv2.line(canvas_top, (x_top, 0), (x_bot, alto - 1), color_linea, 2, cv2.LINE_AA)
        for yk, xk, inl in zip(borde.puntos_y, borde.puntos_x, borde.es_inlier):
            pt = (int(round(xk)), int(round(yk)))
            c_pt = (0, 255, 0) if inl else (0, 0, 255)
            cv2.circle(canvas_top, pt, 3, c_pt, -1, cv2.LINE_AA)

    _dibujar_borde(res.borde_izq, (0, 255, 0))     # Verde: borde izquierdo
    _dibujar_borde(res.borde_der, (255, 220, 0))   # Cian: borde derecho

    # Línea central en y = 150 si existe x_centro
    if res.x_centro is not None:
        xc = int(round(res.x_centro))
        for y in range(0, alto, 14):
            cv2.line(canvas_top, (xc, y), (xc, min(alto - 1, y + 7)), (0, 255, 255), 1, cv2.LINE_AA)
        cv2.circle(canvas_top, (xc, int(y_centro)), 5, (0, 255, 255), -1, cv2.LINE_AA)

    # Etiqueta de estado en esquina superior derecha
    if res.estado == "OK" and res.modo == "AMBOS":
        badge_color = (30, 140, 30)
        badge_txt = "OK | AMBOS"
    elif res.estado == "OK":
        badge_color = (0, 140, 220)
        badge_txt = f"OK | {res.modo}"
    else:
        badge_color = (0, 0, 200)
        badge_txt = "INVALIDA"

    cv2.rectangle(canvas_top, (ancho - 175, 6), (ancho - 6, 32), badge_color, -1)
    cv2.putText(
        canvas_top,
        badge_txt,
        (ancho - 168, 24),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )

    # 3. Panel inferior (600x160): perfil 1D + texto
    panel = np.full((160, ancho, 3), 26, dtype=np.uint8)
    cv2.line(panel, (0, 0), (ancho - 1, 0), (90, 90, 90), 1)

    # Área del gráfico: y in [12, 108]
    y_top_g, y_bot_g = 12, 108
    h_g = y_bot_g - y_top_g
    cv2.rectangle(panel, (0, y_top_g), (ancho - 1, y_bot_g), (50, 50, 50), 1)

    if res.perfil_1d is not None and len(res.perfil_1d) == ancho:
        # Curva perfil 1D normalizado [0 .. 1.15]
        pts = []
        for x in range(ancho):
            val = float(np.clip(res.perfil_1d[x], 0.0, 1.15)) / 1.15
            py = int(round(y_bot_g - val * h_g))
            pts.append([x, py])
        cv2.polylines(panel, [np.array(pts, dtype=np.int32)], False, (230, 230, 230), 1, cv2.LINE_AA)

        # Marcar x_izq, x_der, x_centro en el gráfico
        if res.x_izq is not None:
            xi = int(round(res.x_izq))
            cv2.line(panel, (xi, y_top_g), (xi, y_bot_g), (0, 255, 0), 1)
        if res.x_der is not None:
            xd = int(round(res.x_der))
            cv2.line(panel, (xd, y_top_g), (xd, y_bot_g), (255, 220, 0), 1)
        if res.x_centro is not None:
            xc = int(round(res.x_centro))
            cv2.line(panel, (xc, y_top_g), (xc, y_bot_g), (0, 255, 255), 1)

    # Texto de métricas (2 líneas)
    if res.estado == "OK":
        s_xl = f"{res.x_izq:.1f}" if res.x_izq is not None else "-"
        s_xr = f"{res.x_der:.1f}" if res.x_der is not None else "-"
        s_xc = f"{res.x_centro:.1f}" if res.x_centro is not None else "-"
        s_w = f"{res.ancho_px:.1f}" if res.ancho_px is not None else "-"
        s_sig = f"{res.sigma_borde_px:.2f}" if res.sigma_borde_px is not None else "-"
        s_m = f"{res.pendiente_px_100:+.2f}" if res.pendiente_px_100 is not None else "-"
        linea1 = f"xL={s_xl}  xR={s_xr}  xC={s_xc}  W={s_w}px  sig={s_sig}px  m={s_m}px/100"
        linea2 = f"Filas={res.filas_validas_pct:.0f}%  C_rel={res.contraste_rel:.2f}  C_abs={res.contraste_abs:.1f}"
    else:
        linea1 = f"Motivo: {res.motivo_rechazo}"
        linea2 = f"Filas={res.filas_validas_pct:.0f}%  C_rel={res.contraste_rel:.2f}  C_abs={res.contraste_abs:.1f}"

    cv2.putText(panel, linea1, (8, 128), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (235, 235, 235), 1, cv2.LINE_AA)
    cv2.putText(panel, linea2, (8, 148), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (170, 195, 220), 1, cv2.LINE_AA)

    return np.vstack([canvas_top, panel])


def generar_html_reporte(
    resultados: List[dict],
    ruta_html: str,
    origen: str,
    duracion_s: float,
) -> None:
    total = len(resultados)
    n_ambos = sum(1 for r in resultados if r["estado"] == "OK" and r["modo"] == "AMBOS")
    n_uni = sum(1 for r in resultados if r["estado"] == "OK" and r["modo"] != "AMBOS")
    n_inv = sum(1 for r in resultados if r["estado"] != "OK")

    tarjetas = []
    for r in resultados:
        cat = "ambos" if r["modo"] == "AMBOS" else ("uniborde" if r["estado"] == "OK" else "invalida")
        badge_cls = "ok" if cat == "ambos" else ("uni" if cat == "uniborde" else "inv")
        detalle = (
            f"xL={r['x_izq']} | xR={r['x_der']} | xC={r['x_centro']} | W={r['ancho_px']}px | σ={r['sigma_borde_px']}px"
            if r["estado"] == "OK"
            else f"Motivo: {r['motivo_rechazo']}"
        )
        tarjetas.append(
            f"""
            <div class="card" data-cat="{cat}" data-est="{html.escape(r['estacion'])}">
              <div class="card-head">
                <span class="fname">{html.escape(r['archivo'])}</span>
                <span class="badge {badge_cls}">{html.escape(r['estado'])} / {html.escape(r['modo'])}</span>
              </div>
              <img src="imagenes/{html.escape(r['img_diag'])}" loading="lazy" alt="{html.escape(r['archivo'])}">
              <div class="card-foot">{html.escape(detalle)}</div>
            </div>
            """
        )

    estaciones = sorted({r["estacion"] for r in resultados})
    opts_est = "\n".join(f'<option value="{html.escape(e)}">{html.escape(e)}</option>' for e in estaciones)

    contenido = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Diagnóstico Detector 1D - Coordinómetros RSA</title>
<style>
  body {{ font-family: Segoe UI, Arial, sans-serif; background: #14171c; color: #e6e9ef; margin: 0; padding: 20px; }}
  h1 {{ margin: 0 0 8px 0; font-size: 22px; }}
  .meta {{ color: #9aa5b4; font-size: 13px; margin-bottom: 16px; }}
  .summary {{ display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }}
  .pill {{ background: #1f242d; border: 1px solid #2f3746; border-radius: 8px; padding: 10px 14px; font-size: 14px; }}
  .pill strong {{ font-size: 18px; margin-left: 6px; }}
  .controls {{ display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 18px; align-items: center; }}
  button, select {{ background: #232936; color: #e6e9ef; border: 1px solid #394457; border-radius: 6px; padding: 7px 12px; cursor: pointer; font-size: 13px; }}
  button.active {{ background: #2e6ce6; border-color: #4d85f0; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(460px, 1fr)); gap: 16px; }}
  .card {{ background: #1b2028; border: 1px solid #2d3544; border-radius: 8px; overflow: hidden; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; background: #212731; font-size: 13px; }}
  .fname {{ font-weight: 600; }}
  .badge {{ padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 700; }}
  .badge.ok {{ background: #1f6f3d; color: #fff; }}
  .badge.uni {{ background: #b26a00; color: #fff; }}
  .badge.inv {{ background: #a82020; color: #fff; }}
  .card img {{ width: 100%; display: block; }}
  .card-foot {{ padding: 8px 12px; font-size: 12px; color: #b5c0cf; border-top: 1px solid #2d3544; }}
</style>
</head>
<body>
  <h1>Diagnóstico del Detector 1D de Cable — Coordinómetros RSA</h1>
  <div class="meta">Origen: {html.escape(origen)} &nbsp;|&nbsp; Tiempo total: {duracion_s:.2f} s ({(duracion_s / max(total, 1) * 1000):.1f} ms/foto)</div>
  <div class="summary">
    <div class="pill">Total <strong>{total}</strong></div>
    <div class="pill">OK (AMBOS) <strong style="color:#4ade80">{n_ambos}</strong></div>
    <div class="pill">OK (UNIBORDE) <strong style="color:#fbbf24">{n_uni}</strong></div>
    <div class="pill">INVÁLIDAS <strong style="color:#f87171">{n_inv}</strong></div>
  </div>
  <div class="controls">
    <button class="active" onclick="setCat('all', this)">Todas ({total})</button>
    <button onclick="setCat('ambos', this)">AMBOS ({n_ambos})</button>
    <button onclick="setCat('uniborde', this)">UNIBORDE ({n_uni})</button>
    <button onclick="setCat('invalida', this)">INVÁLIDAS ({n_inv})</button>
    <select id="selEst" onchange="filtrar()">
      <option value="all">Todas las estaciones</option>
      {opts_est}
    </select>
  </div>
  <div class="grid" id="grid">
    {''.join(tarjetas)}
  </div>
<script>
  let catActual = 'all';
  function setCat(c, btn) {{
    catActual = c;
    document.querySelectorAll('.controls button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    filtrar();
  }}
  function filtrar() {{
    const est = document.getElementById('selEst').value;
    document.querySelectorAll('.card').forEach(el => {{
      const okCat = (catActual === 'all') || (el.dataset.cat === catActual);
      const okEst = (est === 'all') || (el.dataset.est === est);
      el.style.display = (okCat && okEst) ? '' : 'none';
    }});
  }}
</script>
</body>
</html>
"""
    with open(ruta_html, "w", encoding="utf-8") as f:
        f.write(contenido)


def recolectar_imagenes(origen: str) -> List[str]:
    rutas = []
    for root, dirs, files in os.walk(origen):
        dirs[:] = sorted(d for d in dirs if not d.startswith("_") and d.lower() not in {"tmp", "temp"})
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() in EXTENSIONES_IMAGEN:
                rutas.append(os.path.join(root, fn))
    return rutas


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prueba del detector 1D de cable sobre un lote de fotografías de muestra."
    )
    parser.add_argument("--origen", default=ORIGEN_DEFECTO, help="Carpeta raíz con las fotos de muestra.")
    parser.add_argument("--salida", default=SALIDA_DEFECTO, help="Carpeta donde guardar CSV, paneles y HTML.")
    parser.add_argument("--no-imagenes", action="store_true", help="No generar paneles PNG de diagnóstico.")
    args = parser.parse_args()

    origen = os.path.abspath(args.origen)
    salida = os.path.abspath(args.salida)
    dir_imgs = os.path.join(salida, "imagenes")

    if not os.path.isdir(origen):
        print(f"[ERROR] No existe la carpeta de origen: {origen}")
        return 1

    os.makedirs(salida, exist_ok=True)
    if not args.no_imagenes:
        os.makedirs(dir_imgs, exist_ok=True)

    rutas = recolectar_imagenes(origen)
    if not rutas:
        print(f"[AVISO] No se encontraron imágenes en: {origen}")
        return 0

    print("============================================================")
    print("  PRUEBA DETECTOR 1D DE CABLE — COORDINÓMETROS RSA")
    print("============================================================")
    print(f"Origen : {origen}")
    print(f"Salida : {salida}")
    print(f"Fotos  : {len(rutas)}\n")

    t0 = time.perf_counter()
    filas_csv: List[dict] = []

    for ruta in rutas:
        archivo = os.path.basename(ruta)
        estacion = _extraer_estacion(ruta, origen)
        res = analizar_imagen(ruta)

        nombre_diag = f"{os.path.splitext(archivo)[0]}_diag.png"
        if not args.no_imagenes:
            panel = generar_panel_diagnostico(res)
            _guardar_imagen_unicode(os.path.join(dir_imgs, nombre_diag), panel)

        fila = {
            "estacion": estacion,
            "archivo": archivo,
            "estado": res.estado,
            "modo": res.modo,
            "x_izq": f"{res.x_izq:.2f}" if res.x_izq is not None else "",
            "x_der": f"{res.x_der:.2f}" if res.x_der is not None else "",
            "x_centro": f"{res.x_centro:.2f}" if res.x_centro is not None else "",
            "ancho_px": f"{res.ancho_px:.2f}" if res.ancho_px is not None else "",
            "pendiente_px_100": f"{res.pendiente_px_100:+.2f}" if res.pendiente_px_100 is not None else "",
            "sigma_borde_px": f"{res.sigma_borde_px:.2f}" if res.sigma_borde_px is not None else "",
            "filas_validas_pct": f"{res.filas_validas_pct:.1f}",
            "contraste_rel": f"{res.contraste_rel:.3f}",
            "contraste_abs": f"{res.contraste_abs:.1f}",
            "motivo_rechazo": res.motivo_rechazo,
            "img_diag": nombre_diag,
        }
        filas_csv.append(fila)

        marca = f"{res.estado:<8} | {res.modo:<8}"
        if res.estado == "OK":
            extra = f"xL={fila['x_izq'] or '-':>6} xR={fila['x_der'] or '-':>6} W={fila['ancho_px'] or '-':>6} sig={fila['sigma_borde_px']:>4} filas={fila['filas_validas_pct']:>5}%"
        else:
            extra = f"motivo={res.motivo_rechazo} (filas={fila['filas_validas_pct']}%, C_rel={fila['contraste_rel']})"
        print(f"  {archivo:<34} | {marca} | {extra}")

    duracion = time.perf_counter() - t0

    # Guardar CSV
    ruta_csv = os.path.join(salida, "resumen_deteccion_1d.csv")
    campos = [
        "estacion",
        "archivo",
        "estado",
        "modo",
        "x_izq",
        "x_der",
        "x_centro",
        "ancho_px",
        "pendiente_px_100",
        "sigma_borde_px",
        "filas_validas_pct",
        "contraste_rel",
        "contraste_abs",
        "motivo_rechazo",
    ]
    with open(ruta_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(filas_csv)

    # Guardar HTML
    ruta_html = os.path.join(salida, "reporte_diagnostico.html")
    if not args.no_imagenes:
        generar_html_reporte(filas_csv, ruta_html, origen, duracion)

    n_ambos = sum(1 for r in filas_csv if r["estado"] == "OK" and r["modo"] == "AMBOS")
    n_izq = sum(1 for r in filas_csv if r["estado"] == "OK" and r["modo"] == "SOLO_IZQ")
    n_der = sum(1 for r in filas_csv if r["estado"] == "OK" and r["modo"] == "SOLO_DER")
    n_inv = sum(1 for r in filas_csv if r["estado"] != "OK")

    print("\n============================================================")
    print(f"  RESUMEN ({len(filas_csv)} fotos en {duracion:.2f} s — {duracion / len(filas_csv) * 1000:.1f} ms/foto)")
    print("============================================================")
    print(f"  OK AMBOS    : {n_ambos}")
    print(f"  OK SOLO_IZQ : {n_izq}")
    print(f"  OK SOLO_DER : {n_der}")
    print(f"  INVALIDAS   : {n_inv}")
    print(f"\n  CSV  : {ruta_csv}")
    if not args.no_imagenes:
        print(f"  HTML : {ruta_html}")
    print("============================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
