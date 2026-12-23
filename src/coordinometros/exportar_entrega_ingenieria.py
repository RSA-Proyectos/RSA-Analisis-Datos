#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Exportador de entregable para Ingeniería Civil (RSA — Presa Chanlud).

Genera una carpeta autocontenida (100% offline) dentro de Resultados\Entrega_Ingenieria\
orientada al ingeniero civil encargado del análisis estructural:

  1. Datos\
       - <ESTACION>_diario.csv (10 archivos): promedio diario con las 3 versiones del
         desplazamiento en mm (Original, Capa 1 estabilizada ópticamente y Capa 2 nivelada
         con embalse/mantenimientos) + nivel diario del embalse.
       - consolidado_diario_coordinometros.csv: tabla matricial diaria unificada con el
         nivel del embalse y las 3 series en mm de las 10 estaciones.
       - eventos_mantenimiento.csv: copia del catálogo de intervenciones físicas.
       - LEEME_INGENIERIA.md: guía concisa sobre los 3 niveles de procesamiento.
  2. Graficas\
       - index_ingenieria.html + <ESTACION>.html + plotly.min.js (offline):
         dos subgráficos sincronizados (Desplazamiento [mm] con selector interactivo
         Original / Capa 1 / Capa 2 / Comparar las 3 + Nivel del Embalse [m]), con
         botón para mostrar/ocultar las marcas de mantenimiento y sin paneles ópticos.
"""

import argparse
import csv
import math
import os
import shutil
import sys
import time
import webbrowser
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs
from plotly.subplots import make_subplots

RESULTADOS_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Resultados"
SUBCARPETA_DEFECTO = "Entrega_Ingenieria"
DIAMETRO_CABLE_MM = 2.0


def _parse_float(val: Optional[str]) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        v = float(s)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except ValueError:
        return None


def _fmt(val: Optional[float], dec: int = 4) -> str:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return ""
    return f"{val:.{dec}f}"


def _reconstruir_desplazamiento_original(
    filas: List[dict],
    tol_ancho_px: float = 18.0,
    ventana_w0: int = 31,
) -> List[Optional[float]]:
    """
    Reconstruye fielmente el desplazamiento original (pre-Capa 1) a partir de los bordes
    crudos guardados en el CSV: mediana móvil de 31 fotos AMBOS sin banda física de ancho,
    desempate local +-8 vecinos y posicion_mm = x_unif * (2.0 / w0) desde x=0.
    """
    n = len(filas)
    if n == 0:
        return []

    idx_ambos = []
    w_ambos = []
    for i, r in enumerate(filas):
        if r.get("estado") == "OK" and r.get("modo") == "AMBOS":
            w = _parse_float(r.get("ancho_px"))
            sig = _parse_float(r.get("sigma_borde_px"))
            if w is not None and (sig is None or sig <= 2.5):
                idx_ambos.append(i)
                w_ambos.append(w)

    w0_global = float(np.median(w_ambos)) if w_ambos else None
    w0_fila: List[Optional[float]] = [w0_global] * n
    if idx_ambos:
        idx_arr = np.asarray(idx_ambos, dtype=np.int64)
        w_arr = np.asarray(w_ambos, dtype=np.float64)
        mitad = max(2, ventana_w0 // 2)
        for i in range(n):
            pos = int(np.searchsorted(idx_arr, i))
            k0 = max(0, pos - mitad)
            k1 = min(len(w_arr), pos + mitad + 1)
            if k1 > k0:
                w0_fila[i] = float(np.median(w_arr[k0:k1]))

    xl_vals = [_parse_float(r.get("x_izq")) for r in filas]
    xr_vals = [_parse_float(r.get("x_der")) for r in filas]

    def _med_vec(arr: List[Optional[float]], i_ref: int, radio: int = 8) -> Optional[float]:
        vec = [
            arr[j]
            for j in range(max(0, i_ref - radio), min(n, i_ref + radio + 1))
            if j != i_ref and arr[j] is not None
        ]
        return float(np.median(vec)) if vec else None

    out: List[Optional[float]] = [None] * n
    pos_base: Optional[float] = None

    for i, r in enumerate(filas):
        if r.get("estado") != "OK":
            continue
        w0 = w0_fila[i]
        if w0 is None or w0 <= 0:
            continue
        xl = xl_vals[i]
        xr = xr_vals[i]
        xc = _parse_float(r.get("x_centro_px"))
        w = _parse_float(r.get("ancho_px"))
        modo = r.get("modo", "")

        x_unif: Optional[float] = None
        if modo == "AMBOS":
            if w is not None and abs(w - w0) > tol_ancho_px:
                ml = _med_vec(xl_vals, i)
                mr = _med_vec(xr_vals, i)
                el = abs(xl - ml) if (xl is not None and ml is not None) else float("inf")
                er = abs(xr - mr) if (xr is not None and mr is not None) else float("inf")
                if er <= el and xr is not None:
                    x_unif = xr - 0.5 * w0
                elif xl is not None:
                    x_unif = xl + 0.5 * w0
                else:
                    x_unif = xc
            else:
                x_unif = xc
        elif modo == "SOLO_IZQ" and xl is not None:
            x_unif = xl + 0.5 * w0
        elif modo == "SOLO_DER" and xr is not None:
            x_unif = xr - 0.5 * w0

        if x_unif is not None:
            pos_mm = x_unif * (DIAMETRO_CABLE_MM / w0)
            if pos_base is None:
                pos_base = pos_mm
            out[i] = pos_mm - pos_base

    return out


def _agregar_diario_estacion(ruta_csv: str) -> List[dict]:
    """Lee *_serie_completa.csv y devuelve lista ordenada de promedios diarios."""
    with open(ruta_csv, "r", encoding="utf-8-sig", newline="") as f:
        filas = list(csv.DictReader(f))
    filas.sort(key=lambda r: (r.get("timestamp", ""), r.get("archivo", "")))

    desp_orig_arr = _reconstruir_desplazamiento_original(filas)

    por_dia: Dict[str, dict] = {}
    for i, r in enumerate(filas):
        ts = r.get("timestamp", "")
        if len(ts) < 10:
            continue
        fecha = ts[:10]
        b = por_dia.setdefault(
            fecha,
            {
                "orig": [],
                "c1": [],
                "c2": [],
                "emb": [],
                "epocas": [],
                "calidades": set(),
            },
        )

        emb = _parse_float(r.get("nivel_embalse_m"))
        if emb is not None:
            b["emb"].append(emb)

        if r.get("estado") != "OK":
            continue

        v_orig = desp_orig_arr[i]
        v_c1 = _parse_float(r.get("desplazamiento_mm"))
        v_c2 = _parse_float(r.get("desplazamiento_nivelado_mm"))
        ep = (r.get("id_epoca") or "").strip()
        cal = (r.get("calidad_nivelacion") or "").strip()

        if v_orig is not None:
            b["orig"].append(v_orig)
        if v_c1 is not None:
            b["c1"].append(v_c1)
        if v_c2 is not None:
            b["c2"].append(v_c2)
        if ep:
            b["epocas"].append(ep)
        if cal and cal != "INVALIDA":
            b["calidades"].add(cal)

    diarios: List[dict] = []
    for fecha in sorted(por_dia.keys()):
        b = por_dia[fecha]
        n_med = max(len(b["c1"]), len(b["orig"]))
        if n_med == 0:
            continue

        if "EMPALME_HS" in b["calidades"]:
            cal_dia = "EMPALME_HS"
        elif "OK" in b["calidades"]:
            cal_dia = "OK"
        elif "OPTICA_SEVERA" in b["calidades"]:
            cal_dia = "OPTICA_SEVERA"
        else:
            cal_dia = ""

        diarios.append(
            {
                "fecha": fecha,
                "n_mediciones_dia": n_med,
                "desplazamiento_original_mm": float(np.mean(b["orig"])) if b["orig"] else None,
                "desplazamiento_capa1_mm": float(np.mean(b["c1"])) if b["c1"] else None,
                "desplazamiento_capa2_mm": float(np.mean(b["c2"])) if b["c2"] else None,
                "nivel_embalse_m": float(np.mean(b["emb"])) if b["emb"] else None,
                "id_epoca": b["epocas"][-1] if b["epocas"] else "",
                "calidad_dia": cal_dia,
            }
        )

    return diarios


def _cargar_eventos_estacion(dir_resultados: str, estacion: str) -> List[dict]:
    ruta = os.path.join(dir_resultados, "eventos_mantenimiento.csv")
    if not os.path.isfile(ruta):
        return []
    out = []
    try:
        with open(ruta, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("estacion") or "").strip().upper() == estacion.upper():
                    if (r.get("metodo") or "").strip().upper() != "IGNORAR":
                        out.append(r)
    except Exception:
        return []
    return out


def _generar_grafica_ingenieria(
    estacion: str,
    diarios: List[dict],
    eventos_est: List[dict],
    ruta_html: str,
) -> dict:
    """
    Genera gráfica interactiva para Ingeniería Civil:
      - Subgráfico 1: Desplazamiento diario [mm] con botones interactivos
        (Capa 2 Nivelada | Capa 1 Óptica | Original | Comparar las 3).
      - Subgráfico 2: Nivel diario del embalse Chanlud [m] sincronizado.
      - Botón toggle para mostrar/ocultar líneas verticales de mantenimientos.
    """
    fechas = [d["fecha"] for d in diarios]
    y_orig = [d["desplazamiento_original_mm"] for d in diarios]
    y_c1 = [d["desplazamiento_capa1_mm"] for d in diarios]
    y_c2 = [d["desplazamiento_capa2_mm"] for d in diarios]
    emb = [d["nivel_embalse_m"] for d in diarios]

    tooltips = []
    for d in diarios:
        t_o = f"{d['desplazamiento_original_mm']:+.3f} mm" if d["desplazamiento_original_mm"] is not None else "—"
        t_1 = f"{d['desplazamiento_capa1_mm']:+.3f} mm" if d["desplazamiento_capa1_mm"] is not None else "—"
        t_2 = f"{d['desplazamiento_capa2_mm']:+.3f} mm" if d["desplazamiento_capa2_mm"] is not None else "—"
        t_e = f"{d['nivel_embalse_m']:.2f} m" if d["nivel_embalse_m"] is not None else "—"
        tooltips.append(
            f"<b>{d['fecha']}</b> (n={d['n_mediciones_dia']} fotos)<br>"
            f"Capa 2 (Nivelada): <b>{t_2}</b><br>"
            f"Capa 1 (Óptica): {t_1}<br>"
            f"Original: {t_o}<br>"
            f"Embalse: {t_e} | Época {d['id_epoca']}"
        )

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.07,
        row_heights=[0.66, 0.34],
        subplot_titles=(
            f"{estacion} — Desplazamiento Diario del Péndulo [mm]",
            "Nivel Diario del Embalse Chanlud [m]",
        ),
    )

    # Trazas en orden fijo: [0]=Capa 2, [1]=Capa 1, [2]=Original, [3]=Embalse
    fig.add_trace(
        go.Scatter(
            x=fechas,
            y=y_c2,
            mode="lines+markers",
            name="Capa 2 — Nivelada (Mantenimientos + Embalse HS)",
            line=dict(color="#1d4ed8", width=2.0),
            marker=dict(size=3.5, color="#1d4ed8"),
            text=tooltips,
            hoverinfo="text",
            visible=True,
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=fechas,
            y=y_c1,
            mode="lines+markers",
            name="Capa 1 — Estabilización Óptica (W0 acotado)",
            line=dict(color="#059669", width=1.7),
            marker=dict(size=3, color="#059669"),
            text=tooltips,
            hoverinfo="text",
            visible=False,
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=fechas,
            y=y_orig,
            mode="lines+markers",
            name="Original — Sin estabilización",
            line=dict(color="#dc2626", width=1.4),
            marker=dict(size=2.5, color="#dc2626"),
            text=tooltips,
            hoverinfo="text",
            visible=False,
        ),
        row=1,
        col=1,
    )

    fig.add_trace(
        go.Scatter(
            x=fechas,
            y=emb,
            mode="lines",
            name="Nivel del Embalse [m]",
            line=dict(color="#0284c7", width=1.8),
            fill="tozeroy",
            fillcolor="rgba(2, 132, 199, 0.14)",
            hovertemplate="<b>%{x}</b><br>Nivel embalse: %{y:.2f} m<extra></extra>",
            visible=True,
        ),
        row=2,
        col=1,
    )

    # Construir shapes y anotaciones discretas de mantenimiento (activables/desactivables)
    shapes_mant = []
    annots_mant = []
    if eventos_est and fechas:
        f_min, f_max = fechas[0], fechas[-1]
        for ev in eventos_est:
            t_ev = (ev.get("timestamp_despues") or "")[:10]
            if not t_ev or t_ev < f_min or t_ev > f_max:
                continue
            tipo = ev.get("tipo_evento", "")
            metodo = ev.get("metodo", "")
            color_ev = "#10b981" if tipo == "CALIBRACION_CONFIRMADA" else ("#7c3aed" if metodo == "HS_EMBALSE" else "#64748b")
            etq = "Calib." if tipo == "CALIBRACION_CONFIRMADA" else ("Brecha HS" if metodo == "HS_EMBALSE" else "Mant.")
            shapes_mant.append(
                dict(
                    type="line",
                    x0=t_ev,
                    x1=t_ev,
                    y0=0,
                    y1=1,
                    xref="x",
                    yref="y domain",
                    line=dict(color=color_ev, width=1.1, dash="dot"),
                )
            )
            annots_mant.append(
                dict(
                    x=t_ev,
                    y=1.0,
                    xref="x",
                    yref="y domain",
                    text=f"{etq} ({t_ev[2:]})",
                    showarrow=False,
                    textangle=-90,
                    xanchor="left",
                    yanchor="top",
                    font=dict(size=9, color=color_ev),
                )
            )

    # Preservar las anotaciones de títulos de los subplots
    annots_base = list(fig.layout.annotations)
    annots_con_mant = annots_base + annots_mant

    fig.update_layout(
        template="plotly_white",
        hovermode="x unified",
        margin=dict(l=65, r=25, t=130, b=45),
        legend=dict(orientation="h", yanchor="bottom", y=1.08, xanchor="left", x=0),
        shapes=shapes_mant,
        annotations=annots_con_mant,
        updatemenus=[
            # Selector de tipo de dato en orden progresivo (abre activo en Capa 2 Nivelada)
            dict(
                type="buttons",
                direction="right",
                active=2,
                x=0.0,
                y=1.22,
                xanchor="left",
                yanchor="top",
                bgcolor="#f8fafc",
                bordercolor="#cbd5e1",
                font=dict(size=11),
                buttons=[
                    dict(
                        label="Original",
                        method="update",
                        args=[{"visible": [False, False, True, True]}],
                    ),
                    dict(
                        label="Capa 1 (Óptica)",
                        method="update",
                        args=[{"visible": [False, True, False, True]}],
                    ),
                    dict(
                        label="Capa 2 (Nivelada)",
                        method="update",
                        args=[{"visible": [True, False, False, True]}],
                    ),
                    dict(
                        label="Comparar las 3",
                        method="update",
                        args=[{"visible": [True, True, True, True]}],
                    ),
                ],
            ),
            # Botón para mostrar / ocultar marcas de mantenimiento
            dict(
                type="buttons",
                direction="right",
                active=0,
                x=1.0,
                y=1.22,
                xanchor="right",
                yanchor="top",
                bgcolor="#f8fafc",
                bordercolor="#cbd5e1",
                font=dict(size=11),
                buttons=[
                    dict(
                        label="Mantenimientos: SÍ",
                        method="relayout",
                        args=[{"shapes": shapes_mant, "annotations": annots_con_mant}],
                    ),
                    dict(
                        label="Mantenimientos: NO",
                        method="relayout",
                        args=[{"shapes": [], "annotations": annots_base}],
                    ),
                ],
            ),
        ],
        xaxis=dict(
            rangeselector=dict(
                x=0.0,
                y=1.01,
                xanchor="left",
                yanchor="bottom",
                buttons=[
                    dict(count=3, label="3M", step="month", stepmode="backward"),
                    dict(count=6, label="6M", step="month", stepmode="backward"),
                    dict(count=1, label="1A", step="year", stepmode="backward"),
                    dict(step="all", label="Todo"),
                ],
            )
        ),
    )

    fig.update_yaxes(title_text="Desplazamiento [mm]", row=1, col=1)
    fig.update_yaxes(title_text="Nivel Embalse [m]", row=2, col=1)
    fig.update_xaxes(title_text="Fecha", row=2, col=1)

    fig.write_html(
        ruta_html,
        include_plotlyjs="plotly.min.js",
        full_html=True,
        config={"responsive": True, "displaylogo": False},
    )

    vals_c2 = [v for v in y_c2 if v is not None]
    vals_c1 = [v for v in y_c1 if v is not None]
    vals_o = [v for v in y_orig if v is not None]
    return {
        "estacion": estacion,
        "archivo_html": os.path.basename(ruta_html),
        "n_dias": len(diarios),
        "p2p_orig": (max(vals_o) - min(vals_o)) if vals_o else 0.0,
        "p2p_c1": (max(vals_c1) - min(vals_c1)) if vals_c1 else 0.0,
        "p2p_c2": (max(vals_c2) - min(vals_c2)) if vals_c2 else 0.0,
        "rango_fechas": f"{fechas[0]} → {fechas[-1]}" if fechas else "-",
        "n_eventos": len(eventos_est),
    }


def _generar_index_ingenieria(metas: List[dict], ruta_index: str) -> None:
    """Genera el dashboard maestro offline orientado a Ingeniería Civil."""
    botones_html = []
    for idx, m in enumerate(metas):
        activo = " active" if idx == 0 else ""
        botones_html.append(
            f"""
            <button class="nav-btn{activo}" onclick="cargarEstacion('{m['archivo_html']}', this)">
              <div class="nav-title">{m['estacion']}</div>
              <div class="nav-sub">{m['n_dias']:,} días | Δp2p C2: <b>{m['p2p_c2']:.2f} mm</b></div>
              <div class="nav-sub2">Orig: {m['p2p_orig']:.2f} | C1: {m['p2p_c1']:.2f} mm | Ev: {m['n_eventos']}</div>
            </button>"""
        )

    primero = metas[0]["archivo_html"] if metas else ""
    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Presa Chanlud — Desplazamientos de Coordinómetros (Ingeniería Civil)</title>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      display: flex; height: 100vh; overflow: hidden; background: #f1f5f9; color: #0f172a;
    }}
    aside {{
      width: 280px; background: #0f172a; color: #f8fafc;
      display: flex; flex-direction: column; border-right: 1px solid #1e293b; flex-shrink: 0;
    }}
    .brand {{ padding: 16px 16px 12px; border-bottom: 1px solid #1e293b; }}
    .brand h1 {{ font-size: 15px; font-weight: 700; letter-spacing: 0.2px; }}
    .brand p {{ font-size: 11px; color: #94a3b8; margin-top: 4px; line-height: 1.35; }}
    .nav-list {{ overflow-y: auto; padding: 10px; flex: 1; display: flex; flex-direction: column; gap: 6px; }}
    .nav-btn {{
      text-align: left; width: 100%; padding: 9px 11px; border: 1px solid transparent;
      border-radius: 7px; background: #1e293b; color: #e2e8f0; cursor: pointer; transition: all 0.15s ease;
    }}
    .nav-btn:hover {{ background: #334155; }}
    .nav-btn.active {{ background: #1d4ed8; border-color: #60a5fa; color: #ffffff; }}
    .nav-title {{ font-size: 13px; font-weight: 700; }}
    .nav-sub {{ font-size: 11px; color: #cbd5e1; margin-top: 2px; }}
    .nav-sub2 {{ font-size: 10px; color: #94a3b8; margin-top: 1px; }}
    .nav-btn.active .nav-sub, .nav-btn.active .nav-sub2 {{ color: #e0f2fe; }}
    .nota-capas {{
      padding: 10px 14px; font-size: 10.5px; color: #cbd5e1;
      border-top: 1px solid #1e293b; line-height: 1.45; background: #0b1220;
    }}
    .nota-capas b {{ color: #f8fafc; }}
    main {{ flex: 1; display: flex; flex-direction: column; min-width: 0; }}
    iframe {{ width: 100%; height: 100%; border: none; background: #ffffff; }}
  </style>
</head>
<body>
  <aside>
    <div class="brand">
      <h1>Coordinómetros — Presa Chanlud</h1>
      <p>Entrega para Ingeniería Civil (Promedios diarios en mm + Nivel de Embalse)</p>
    </div>
    <div class="nav-list">
      {''.join(botones_html)}
    </div>
    <div class="nota-capas">
      <b>Niveles de procesamiento:</b><br>
      • <b>Original:</b> lectura 1D cruda inicial.<br>
      • <b>Capa 1:</b> estabilización óptica de escala (W0 acotado 190–265 px).<br>
      • <b>Capa 2:</b> nivelación de mantenimientos (mediana 24h) y brechas largas (modelo HS con embalse).<br>
      <span style="color:#94a3b8;">Datos CSV diarios en carpeta <code>../Datos/</code></span>
    </div>
  </aside>
  <main>
    <iframe id="visor" src="{primero}"></iframe>
  </main>
  <script>
    function cargarEstacion(archivo, btn) {{
      document.getElementById('visor').src = archivo;
      document.querySelectorAll('.nav-btn').forEach(b => b.classList.remove('active'));
      if (btn) btn.classList.add('active');
    }}
  </script>
</body>
</html>
"""
    with open(ruta_index, "w", encoding="utf-8") as f:
        f.write(html)


def _escribir_leeme(ruta_md: str, metas: List[dict]) -> None:
    lineas = [
        "# Entrega de Datos de Coordinómetros Ópticos — Presa Chanlud (Ingeniería Civil)",
        "",
        f"- **Fecha de generación:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "- **Resolución temporal:** Promedios diarios (1 registro por día con mediciones válidas).",
        "- **Unidad de desplazamiento:** Milímetros (`mm`), calibrados con diámetro nominal del hilo `2.0 mm`.",
        "- **Unidad de embalse:** Metros (`m`), a partir de `Niveles Chanlud 2019-2026.csv`.",
        "",
        "## Contenido de esta carpeta",
        "",
        "1. **`Graficas/index_ingenieria.html`** — Visualizador interactivo **100 % offline** (abrir con Chrome/Edge). Permite alternar en cada equipo entre **Capa 2 (Nivelada)**, **Capa 1 (Óptica)**, **Original** o **Comparar las 3**, junto al nivel del embalse sincronizado y con opción para mostrar/ocultar las fechas de mantenimiento.",
        "2. **`Datos/<ESTACION>_diario.csv`** — Un archivo CSV por equipo (UTF-8, separador `,`, punto decimal `.`) con las columnas:",
        "   - `fecha`: día (`YYYY-MM-DD`).",
        "   - `n_mediciones_dia`: cantidad de fotografías válidas promediadas en el día (máximo típico: 12).",
        "   - `desplazamiento_original_mm`: lectura 1D cruda inicial (sin filtro físico de ancho ni nivelación).",
        "   - `desplazamiento_capa1_mm`: lectura con estabilización óptica de escala (`W0` acotado a `[190, 265] px` y rescate de bordes sanos; elimina falsos saltos por desenfoque/sombras manteniendo los saltos físicos de mantenimiento).",
        "   - `desplazamiento_capa2_mm`: serie continua recomendada para análisis estructural; compensa los saltos por mantenimiento/calibración (`MEDIANA_24H`), empalma brechas largas mediante regresión robusta Hidrostática–Estacional (`HS_EMBALSE`) y omite días con empañamiento óptico extremo (`OPTICA_SEVERA`).",
        "   - `nivel_embalse_m`: promedio diario de la cota del embalse.",
        "   - `id_epoca` y `calidad_dia`: trazabilidad de época instrumental (`OK`, `EMPALME_HS`, `OPTICA_SEVERA`).",
        "3. **`Datos/consolidado_diario_coordinometros.csv`** — Tabla matricial diaria con el nivel del embalse y las 3 columnas en mm de las 10 estaciones alineadas por fecha.",
        "4. **`Datos/eventos_mantenimiento.csv`** — Catálogo auditable de las fechas de calibración, mantenimiento y brechas largas aplicadas en la Capa 2.",
        "",
        "## Resumen por estación (rango pico-a-pico diario en mm)",
        "",
        "| Estación | Días válidos | Rango fechas | Δp2p Original (mm) | Δp2p Capa 1 (mm) | Δp2p Capa 2 (mm) | Eventos |",
        "| :--- | :---: | :--- | :---: | :---: | :---: | :---: |",
    ]
    for m in metas:
        lineas.append(
            f"| **{m['estacion']}** | {m['n_dias']:,} | {m['rango_fechas']} | "
            f"{m['p2p_orig']:.2f} | {m['p2p_c1']:.2f} | **{m['p2p_c2']:.2f}** | {m['n_eventos']} |"
        )
    lineas.append("")
    with open(ruta_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas))


def ejecutar_exportacion(
    dir_resultados: str,
    dir_salida: str,
    abrir_navegador: bool = True,
) -> int:
    if not os.path.isdir(dir_resultados):
        print(f"[ERROR] No existe la carpeta de resultados: {dir_resultados}")
        return 1

    dir_datos = os.path.join(dir_salida, "Datos")
    dir_graficas = os.path.join(dir_salida, "Graficas")
    os.makedirs(dir_datos, exist_ok=True)
    os.makedirs(dir_graficas, exist_ok=True)

    # Copiar plotly.min.js para que Entrega_Ingenieria sea 100% autocontenida offline
    ruta_js = os.path.join(dir_graficas, "plotly.min.js")
    if not os.path.isfile(ruta_js):
        with open(ruta_js, "w", encoding="utf-8") as f:
            f.write(get_plotlyjs())

    t0 = time.perf_counter()
    print("============================================================")
    print("  EXPORTACIÓN PARA INGENIERÍA CIVIL (DATOS + GRÁFICAS)      ")
    print("============================================================")
    print(f"Origen CSV : {dir_resultados}")
    print(f"Salida     : {dir_salida}\n")

    estaciones_csv: List[Tuple[str, str]] = []
    for lado in ("DER", "IZQ"):
        p_lado = os.path.join(dir_resultados, lado)
        if not os.path.isdir(p_lado):
            continue
        for est in sorted(os.listdir(p_lado)):
            p_csv = os.path.join(p_lado, est, f"{est}_serie_completa.csv")
            if os.path.isfile(p_csv):
                estaciones_csv.append((est, p_csv))

    if not estaciones_csv:
        print("[AVISO] No se encontraron archivos *_serie_completa.csv.")
        return 0

    metas: List[dict] = []
    consolidado: Dict[str, dict] = {}
    est_nombres: List[str] = []

    campos_diario = [
        "fecha",
        "n_mediciones_dia",
        "desplazamiento_original_mm",
        "desplazamiento_capa1_mm",
        "desplazamiento_capa2_mm",
        "nivel_embalse_m",
        "id_epoca",
        "calidad_dia",
    ]

    for est, ruta_csv in estaciones_csv:
        est_nombres.append(est)
        diarios = _agregar_diario_estacion(ruta_csv)
        eventos_est = _cargar_eventos_estacion(dir_resultados, est)

        # Guardar CSV diario individual
        ruta_diario = os.path.join(dir_datos, f"{est}_diario.csv")
        with open(ruta_diario, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=campos_diario)
            w.writeheader()
            for d in diarios:
                w.writerow(
                    {
                        "fecha": d["fecha"],
                        "n_mediciones_dia": d["n_mediciones_dia"],
                        "desplazamiento_original_mm": _fmt(d["desplazamiento_original_mm"], 4),
                        "desplazamiento_capa1_mm": _fmt(d["desplazamiento_capa1_mm"], 4),
                        "desplazamiento_capa2_mm": _fmt(d["desplazamiento_capa2_mm"], 4),
                        "nivel_embalse_m": _fmt(d["nivel_embalse_m"], 3),
                        "id_epoca": d["id_epoca"],
                        "calidad_dia": d["calidad_dia"],
                    }
                )

        # Acumular para consolidado diario
        for d in diarios:
            row_c = consolidado.setdefault(d["fecha"], {"fecha": d["fecha"], "_emb": []})
            if d["nivel_embalse_m"] is not None:
                row_c["_emb"].append(d["nivel_embalse_m"])
            row_c[f"{est}_original_mm"] = _fmt(d["desplazamiento_original_mm"], 4)
            row_c[f"{est}_capa1_mm"] = _fmt(d["desplazamiento_capa1_mm"], 4)
            row_c[f"{est}_capa2_mm"] = _fmt(d["desplazamiento_capa2_mm"], 4)

        # Generar gráfica HTML individual
        ruta_html = os.path.join(dir_graficas, f"{est}.html")
        meta = _generar_grafica_ingenieria(est, diarios, eventos_est, ruta_html)
        metas.append(meta)
        print(
            f"  [OK] {est:<9} | {meta['n_dias']:>4} días | "
            f"Δp2p Orig={meta['p2p_orig']:5.2f} -> C1={meta['p2p_c1']:5.2f} -> C2={meta['p2p_c2']:5.2f} mm"
        )

    # Guardar CSV consolidado diario
    campos_cons = ["fecha", "nivel_embalse_m"]
    for est in est_nombres:
        campos_cons.extend([f"{est}_original_mm", f"{est}_capa1_mm", f"{est}_capa2_mm"])

    ruta_cons = os.path.join(dir_datos, "consolidado_diario_coordinometros.csv")
    with open(ruta_cons, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos_cons, extrasaction="ignore")
        w.writeheader()
        for fecha in sorted(consolidado.keys()):
            rc = consolidado[fecha]
            emb_list = rc.get("_emb", [])
            rc["nivel_embalse_m"] = _fmt(float(np.mean(emb_list)), 3) if emb_list else ""
            w.writerow(rc)

    # Copiar eventos_mantenimiento.csv y modelo_hs_estaciones.csv si existen
    for aux in ("eventos_mantenimiento.csv", "modelo_hs_estaciones.csv"):
        src_aux = os.path.join(dir_resultados, aux)
        if os.path.isfile(src_aux):
            shutil.copy2(src_aux, os.path.join(dir_datos, aux))

    # Generar dashboard maestro y LEEME
    ruta_index = os.path.join(dir_graficas, "index_ingenieria.html")
    _generar_index_ingenieria(metas, ruta_index)
    _escribir_leeme(os.path.join(dir_salida, "LEEME_INGENIERIA.md"), metas)

    dt = time.perf_counter() - t0
    print(f"\n[OK] Entrega para Ingeniería Civil generada en {dt:.2f} s.")
    print(f"  Carpeta    : {dir_salida}")
    print(f"  Consolidado: {ruta_cons} ({len(consolidado)} días)")
    print(f"  Dashboard  : {ruta_index}")
    print("============================================================")

    if abrir_navegador:
        webbrowser.open(f"file:///{ruta_index.replace(os.sep, '/')}")
    return 0


def asistente_interactivo() -> argparse.Namespace:
    print("============================================================")
    print("  EXPORTAR ENTREGA PARA INGENIERÍA CIVIL (RSA)              ")
    print("============================================================\n")
    origen = input(f"Carpeta raíz de resultados CSV [{RESULTADOS_DEFECTO}]: ").strip().strip('"') or RESULTADOS_DEFECTO
    sal_def = os.path.join(origen, SUBCARPETA_DEFECTO)
    salida = input(f"Carpeta de entrega [{sal_def}]: ").strip().strip('"') or sal_def
    return argparse.Namespace(origen=origen, salida=salida, no_abrir=False)


def main() -> int:
    if len(sys.argv) == 1:
        args = asistente_interactivo()
    else:
        parser = argparse.ArgumentParser(
            description="Exporta promedios diarios (Original, Capa 1, Capa 2) y dashboard offline para Ingeniería Civil."
        )
        parser.add_argument("--origen", default=RESULTADOS_DEFECTO, help="Carpeta raíz de resultados CSV.")
        parser.add_argument(
            "--salida",
            default=None,
            help="Subcarpeta de entrega (defecto: <origen>/Entrega_Ingenieria).",
        )
        parser.add_argument("--no-abrir", action="store_true", help="No abrir el navegador al finalizar.")
        args = parser.parse_args()
        if not args.salida:
            args.salida = os.path.join(os.path.abspath(args.origen), SUBCARPETA_DEFECTO)

    return ejecutar_exportacion(
        dir_resultados=os.path.abspath(args.origen),
        dir_salida=os.path.abspath(args.salida),
        abrir_navegador=not args.no_abrir,
    )


if __name__ == "__main__":
    sys.exit(main())
