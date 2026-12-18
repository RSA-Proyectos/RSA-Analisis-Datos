#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Utilidades de generación de paneles visuales de diagnóstico para el detector 1D.
"""

import os
from typing import Optional
import cv2
import numpy as np

from .detector_cable_1d import ResultadoDeteccion, _leer_imagen_unicode


def guardar_imagen_unicode(ruta: str, img: np.ndarray, calidad_jpg: int = 82) -> bool:
    """Guarda una imagen soportando rutas Unicode en Windows."""
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    ext = os.path.splitext(ruta)[1].lower() or ".jpg"
    params = []
    if ext in {".jpg", ".jpeg"}:
        params = [int(cv2.IMWRITE_JPEG_QUALITY), int(calidad_jpg)]
    ok, buf = cv2.imencode(ext, img, params)
    if not ok:
        return False
    buf.tofile(ruta)
    return True


def generar_panel_diagnostico(
    res: ResultadoDeteccion,
    img_bgr: Optional[np.ndarray] = None,
    alerta_extra: str = "",
) -> np.ndarray:
    """
    Construye un panel visual de 600x460 px:
      - Superior (600x300): fotografía original con filas PWM, inliers/outliers y bordes.
      - Inferior (600x160): perfil 1D normalizado y resumen numérico.
    """
    img = img_bgr if img_bgr is not None else _leer_imagen_unicode(res.ruta)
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

    # Barra de filas iluminadas en margen izquierdo (5 px)
    if res.mascara_filas is not None and len(res.mascara_filas) == alto:
        for y in range(alto):
            color = (0, 200, 0) if res.mascara_filas[y] else (0, 0, 180)
            canvas_top[y, 0:5] = color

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

    if res.x_centro is not None:
        xc = int(round(res.x_centro))
        for y in range(0, alto, 14):
            cv2.line(canvas_top, (xc, y), (xc, min(alto - 1, y + 7)), (0, 255, 255), 1, cv2.LINE_AA)
        cv2.circle(canvas_top, (xc, int(y_centro)), 5, (0, 255, 255), -1, cv2.LINE_AA)

    # Etiqueta de estado
    if alerta_extra:
        badge_color = (0, 100, 230)
        badge_txt = alerta_extra[:18]
    elif res.estado == "OK" and res.modo == "AMBOS":
        badge_color = (30, 140, 30)
        badge_txt = "OK | AMBOS"
    elif res.estado == "OK":
        badge_color = (0, 140, 220)
        badge_txt = f"OK | {res.modo}"
    else:
        badge_color = (0, 0, 200)
        badge_txt = "INVALIDA"

    cv2.rectangle(canvas_top, (ancho - 185, 6), (ancho - 6, 32), badge_color, -1)
    cv2.putText(
        canvas_top,
        badge_txt,
        (ancho - 178, 24),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.52,
        (255, 255, 255),
        1,
        cv2.LINE_AA,
    )

    # Panel inferior (600x160): perfil 1D + texto
    panel = np.full((160, ancho, 3), 26, dtype=np.uint8)
    cv2.line(panel, (0, 0), (ancho - 1, 0), (90, 90, 90), 1)

    y_top_g, y_bot_g = 12, 108
    h_g = y_bot_g - y_top_g
    cv2.rectangle(panel, (0, y_top_g), (ancho - 1, y_bot_g), (50, 50, 50), 1)

    if res.perfil_1d is not None and len(res.perfil_1d) == ancho:
        pts = []
        for x in range(ancho):
            val = float(np.clip(res.perfil_1d[x], 0.0, 1.15)) / 1.15
            py = int(round(y_bot_g - val * h_g))
            pts.append([x, py])
        cv2.polylines(panel, [np.array(pts, dtype=np.int32)], False, (230, 230, 230), 1, cv2.LINE_AA)

        if res.x_izq is not None:
            xi = int(round(res.x_izq))
            cv2.line(panel, (xi, y_top_g), (xi, y_bot_g), (0, 255, 0), 1)
        if res.x_der is not None:
            xd = int(round(res.x_der))
            cv2.line(panel, (xd, y_top_g), (xd, y_bot_g), (255, 220, 0), 1)
        if res.x_centro is not None:
            xc = int(round(res.x_centro))
            cv2.line(panel, (xc, y_top_g), (xc, y_bot_g), (0, 255, 255), 1)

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
