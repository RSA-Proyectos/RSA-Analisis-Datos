#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Visualizador interactivo offline de series temporales de desplazamiento [mm]
para los coordinómetros ópticos de la RSA.

Genera en <RESULTADOS>/Graficas/:
  - plotly.min.js             : copia local de Plotly (100% offline).
  - <ESTACION>.html           : gráfica interactiva WebGL (Desplazamiento [mm] + Ancho [px] sincronizados).
  - index_coordinometros.html : tablero maestro con navegación rápida por las 10 estaciones.
"""

import argparse
import csv
from datetime import datetime
import html
import os
import sys
import time
import webbrowser
from typing import Dict, List, Optional, Tuple

import numpy as np
from plotly.offline import get_plotlyjs
import plotly.graph_objects as go
from plotly.subplots import make_subplots

RESULTADOS_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Resultados"


def _parse_float(val: str) -> Optional[float]:
    if not val:
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _media_movil_temporal(
    ts_iso: List[str],
    vals: List[float],
    ventana_horas: float = 24.0,
) -> Tuple[List[str], List[float]]:
    """
    Calcula una media móvil centrada en ventana de tiempo real (horas),
    sin mezclar puntos separados por brechas largas de datos.
    """
    n = len(vals)
    if n < 3 or ventana_horas <= 0:
        return [], []

    segundos = np.empty(n, dtype=np.float64)
    for i, s in enumerate(ts_iso):
        segundos[i] = datetime.fromisoformat(s).timestamp()

    y = np.asarray(vals, dtype=np.float64)
    media_ventana = 0.5 * ventana_horas * 3600.0
    out_ts: List[str] = []
    out_y: List[float] = []

    izq = 0
    der = 0
    for i in range(n):
        t_i = segundos[i]
        while izq < n and segundos[izq] < t_i - media_ventana:
            izq += 1
        while der < n and segundos[der] <= t_i + media_ventana:
            der += 1
        if der - izq >= 2:
            out_ts.append(ts_iso[i])
            out_y.append(float(np.mean(y[izq:der])))
    return out_ts, out_y


def descubrir_csv_estaciones(
    dir_resultados: str,
    filtro_estacion: Optional[str] = None,
    filtro_anio: Optional[str] = None,
) -> List[Tuple[str, str, str]]:
    """
    Retorna lista ordenada de (lado, estacion, ruta_csv).
    """
    encontrados: List[Tuple[str, str, str]] = []
    est_norm = filtro_estacion.upper().strip() if filtro_estacion else None
    anio_norm = filtro_anio.strip() if filtro_anio else None

    for lado in ("DER", "IZQ"):
        ruta_lado = os.path.join(dir_resultados, lado)
        if not os.path.isdir(ruta_lado):
            continue
        for est in sorted(os.listdir(ruta_lado)):
            ruta_est = os.path.join(ruta_lado, est)
            if not os.path.isdir(ruta_est):
                continue
            est_up = est.upper()
            if est_norm and est_up != est_norm:
                continue

            if anio_norm:
                ruta_csv = os.path.join(ruta_est, f"{est_up}_{anio_norm}.csv")
            else:
                ruta_csv = os.path.join(ruta_est, f"{est_up}_serie_completa.csv")

            if os.path.isfile(ruta_csv):
                encontrados.append((lado, est_up, ruta_csv))

    return encontrados


def _cargar_eventos_estacion(dir_resultados: str, estacion: str) -> List[dict]:
    """Carga eventos activos de mantenimiento para una estación desde eventos_mantenimiento.csv."""
    ruta = os.path.join(dir_resultados, "eventos_mantenimiento.csv")
    if not os.path.isfile(ruta):
        return []
    out: List[dict] = []
    try:
        with open(ruta, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if (r.get("estacion") or "").strip().upper() == estacion.upper():
                    if (r.get("metodo") or "").strip().upper() != "IGNORAR":
                        out.append(r)
    except Exception:
        return []
    return out


def generar_grafica_estacion(
    estacion: str,
    ruta_csv: str,
    ruta_html_out: str,
    ventana_horas: float = 24.0,
    anio: Optional[str] = None,
    eventos_est: Optional[List[dict]] = None,
) -> dict:
    """Lee el CSV de una estación y genera su HTML interactivo con Plotly WebGL."""
    ts_ambos, y_ambos, txt_ambos = [], [], []
    ts_uni, y_uni, txt_uni = [], [], []
    ts_alerta, y_alerta, txt_alerta = [], [], []
    ts_crudo, y_crudo = [], []
    ts_todos_ok, y_todos_ok = [], []

    ts_emb, val_emb = [], []
    ts_w, val_w, val_w0 = [], [], []
    total_filas = 0
    n_invalidas = 0
    tiene_nivelado = False

    with open(ruta_csv, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        campos = set(reader.fieldnames or [])
        tiene_nivelado = "desplazamiento_nivelado_mm" in campos
        for r in reader:
            total_filas += 1
            estado = r.get("estado", "")
            ts = r.get("timestamp", "")

            emb = _parse_float(r.get("nivel_embalse_m", ""))
            if emb is not None and ts:
                ts_emb.append(ts)
                val_emb.append(emb)

            if estado != "OK" or not ts:
                n_invalidas += 1
                continue

            desp_crudo = _parse_float(r.get("desplazamiento_mm", ""))
            desp_niv = _parse_float(r.get("desplazamiento_nivelado_mm", "")) if tiene_nivelado else None
            cal_niv = r.get("calidad_nivelacion", "")
            ep_id = r.get("id_epoca", "")
            pos = _parse_float(r.get("posicion_mm", ""))
            w = _parse_float(r.get("ancho_px", ""))
            w0 = _parse_float(r.get("w0_tramo_px", ""))
            modo = r.get("modo", "")
            alerta = r.get("alerta_ancho", "0") == "1"
            archivo = r.get("archivo", "")
            sig = r.get("sigma_borde_px", "")

            if desp_crudo is not None:
                ts_crudo.append(ts)
                y_crudo.append(desp_crudo)

            if w is not None:
                ts_w.append(ts)
                val_w.append(w)
                val_w0.append(w0 if w0 is not None else np.nan)

            # En modo nivelado, usar desplazamiento_nivelado_mm (omite OPTICA_SEVERA); si no, usar crudo
            desp_plot = desp_niv if tiene_nivelado else desp_crudo
            if desp_plot is None:
                continue

            extra_niv = (
                f"Nivelado: {desp_niv:+.4f} mm (Época {ep_id}, {cal_niv})<br>"
                f"Crudo: {desp_crudo:+.4f} mm<br>"
                if (tiene_nivelado and desp_niv is not None and desp_crudo is not None)
                else f"Desplazamiento: {desp_plot:+.4f} mm<br>"
            )
            extra_emb = f"Embalse: {emb:.2f} m<br>" if emb is not None else ""
            tooltip = (
                f"<b>{ts.replace('T', ' ')}</b><br>"
                f"{extra_niv}"
                f"{extra_emb}"
                f"Posición abs: {pos:.4f} mm<br>"
                f"Modo: {modo} | Alerta W: {'SÍ' if alerta else 'NO'}<br>"
                f"Ancho: {w if w is not None else '-'} px (W0={w0 if w0 is not None else '-'}) | σ={sig} px<br>"
                f"Archivo: {archivo}"
            )

            if alerta:
                ts_alerta.append(ts)
                y_alerta.append(desp_plot)
                txt_alerta.append(tooltip)
            elif modo == "AMBOS":
                ts_ambos.append(ts)
                y_ambos.append(desp_plot)
                txt_ambos.append(tooltip)
            else:
                ts_uni.append(ts)
                y_uni.append(desp_plot)
                txt_uni.append(tooltip)

            ts_todos_ok.append(ts)
            y_todos_ok.append(desp_plot)

    ts_suav, y_suav = _media_movil_temporal(ts_todos_ok, y_todos_ok, ventana_horas=ventana_horas)

    tiene_embalse = len(ts_emb) > 0
    if tiene_embalse:
        fig = make_subplots(
            rows=3,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.05,
            row_heights=[0.56, 0.22, 0.22],
            subplot_titles=(
                f"{estacion}{f' ({anio})' if anio else ''} — Desplazamiento 1D {'Nivelado' if tiene_nivelado else 'del Cable'} [mm]",
                "Nivel del Embalse Chanlud [m]",
                "Diagnóstico Óptico: Ancho medido [px] vs W0 de tramo [px]",
            ),
        )
        row_emb = 2
        row_w = 3
    else:
        fig = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            vertical_spacing=0.06,
            row_heights=[0.72, 0.28],
            subplot_titles=(
                f"{estacion}{f' ({anio})' if anio else ''} — Desplazamiento 1D {'Nivelado' if tiene_nivelado else 'del Cable'} [mm]",
                "Diagnóstico Óptico: Ancho medido [px] vs W0 de tramo [px]",
            ),
        )
        row_emb = None
        row_w = 2

    # Subgráfico 1: Desplazamiento [mm]
    if tiene_nivelado and ts_crudo:
        fig.add_trace(
            go.Scattergl(
                x=ts_crudo,
                y=y_crudo,
                mode="lines",
                name="Crudo Capa 1 (sin nivelar)",
                line=dict(color="#cbd5e1", width=1.1),
                visible="legendonly",
                hovertemplate="<b>%{x}</b><br>Crudo: %{y:+.4f} mm<extra></extra>",
            ),
            row=1,
            col=1,
        )

    if ts_ambos:
        fig.add_trace(
            go.Scattergl(
                x=ts_ambos,
                y=y_ambos,
                mode="markers",
                name=f"AMBOS ({len(ts_ambos)})",
                marker=dict(size=4, color="#3b82f6", opacity=0.75),
                text=txt_ambos,
                hoverinfo="text",
            ),
            row=1,
            col=1,
        )

    if ts_uni:
        fig.add_trace(
            go.Scattergl(
                x=ts_uni,
                y=y_uni,
                mode="markers",
                name=f"UNIBORDE ({len(ts_uni)})",
                marker=dict(size=5, color="#f59e0b", opacity=0.85),
                text=txt_uni,
                hoverinfo="text",
            ),
            row=1,
            col=1,
        )

    if ts_alerta:
        fig.add_trace(
            go.Scattergl(
                x=ts_alerta,
                y=y_alerta,
                mode="markers",
                name=f"ALERTA_ANCHO ({len(ts_alerta)})",
                marker=dict(size=6, color="#ef4444", symbol="triangle-up", opacity=0.9),
                text=txt_alerta,
                hoverinfo="text",
            ),
            row=1,
            col=1,
        )

    if ts_suav:
        fig.add_trace(
            go.Scattergl(
                x=ts_suav,
                y=y_suav,
                mode="lines",
                name=f"Media móvil ({ventana_horas:g} h)",
                line=dict(color="#111827", width=1.8),
                hovertemplate="<b>%{x}</b><br>Media móvil: %{y:+.4f} mm<extra></extra>",
            ),
            row=1,
            col=1,
        )

    # Líneas verticales de eventos de mantenimiento / calibración / brechas HS
    if eventos_est and ts_todos_ok:
        ts_min, ts_max = ts_todos_ok[0], ts_todos_ok[-1]
        for ev in eventos_est:
            t_ev = ev.get("timestamp_despues", "")
            if not t_ev or t_ev < ts_min or t_ev > ts_max:
                continue
            tipo = ev.get("tipo_evento", "")
            metodo = ev.get("metodo", "")
            off = ev.get("offset_tara_mm", "")
            color_ev = "#10b981" if tipo == "CALIBRACION_CONFIRMADA" else ("#8b5cf6" if metodo == "HS_EMBALSE" else "#64748b")
            fig.add_vline(
                x=t_ev,
                line_width=1.2,
                line_dash="dot",
                line_color=color_ev,
                row=1,
                col=1,
            )
            fig.add_annotation(
                x=t_ev,
                y=1.0,
                yref="y domain",
                text=f"{ev.get('id_evento', '').split('_')[-1]} ({metodo[:3]} {off})",
                showarrow=False,
                textangle=-90,
                xanchor="left",
                yanchor="top",
                font=dict(size=9, color=color_ev),
            )

    # Subgráfico 2 (opcional): Nivel del embalse [m]
    if tiene_embalse and row_emb is not None:
        fig.add_trace(
            go.Scattergl(
                x=ts_emb,
                y=val_emb,
                mode="lines",
                name="Nivel embalse [m]",
                line=dict(color="#0284c7", width=1.6),
                fill="tozeroy",
                fillcolor="rgba(2, 132, 199, 0.12)",
                hovertemplate="<b>%{x}</b><br>Embalse: %{y:.2f} m<extra></extra>",
            ),
            row=row_emb,
            col=1,
        )

    # Subgráfico inferior: Ancho [px] y W0
    if ts_w:
        fig.add_trace(
            go.Scattergl(
                x=ts_w,
                y=val_w,
                mode="markers",
                name="Ancho medido [px]",
                marker=dict(size=3, color="#64748b", opacity=0.55),
                hovertemplate="<b>%{x}</b><br>Ancho: %{y:.1f} px<extra></extra>",
            ),
            row=row_w,
            col=1,
        )
        fig.add_trace(
            go.Scattergl(
                x=ts_w,
                y=val_w0,
                mode="lines",
                name="W0 tramo [px]",
                line=dict(color="#10b981", width=1.8, dash="dash"),
                hovertemplate="<b>%{x}</b><br>W0 tramo: %{y:.1f} px<extra></extra>",
            ),
            row=row_w,
            col=1,
        )

    fig.update_layout(
        template="plotly_white",
        hovermode="closest",
        margin=dict(l=65, r=25, t=55, b=40),
        legend=dict(orientation="h", yanchor="bottom", y=1.03, xanchor="left", x=0),
        xaxis=dict(
            rangeselector=dict(
                buttons=[
                    dict(count=1, label="1M", step="month", stepmode="backward"),
                    dict(count=6, label="6M", step="month", stepmode="backward"),
                    dict(count=1, label="1A", step="year", stepmode="backward"),
                    dict(step="all", label="Todo"),
                ]
            )
        ),
    )
    fig.update_yaxes(title_text="Desplazamiento [mm]", row=1, col=1)
    if tiene_embalse and row_emb is not None:
        fig.update_yaxes(title_text="Embalse [m]", row=row_emb, col=1)
    fig.update_yaxes(title_text="Ancho [px]", row=row_w, col=1)
    fig.update_xaxes(title_text="Fecha y hora", row=row_w, col=1)

    fig.write_html(
        ruta_html_out,
        include_plotlyjs="plotly.min.js",
        full_html=True,
        config={"responsive": True, "displaylogo": False},
    )

    n_ok = len(ts_todos_ok)
    p2p_mm = (max(y_todos_ok) - min(y_todos_ok)) if y_todos_ok else 0.0
    w0_med = float(np.nanmedian(val_w0)) if val_w0 else 0.0
    fecha_ini = ts_todos_ok[0][:10] if ts_todos_ok else "-"
    fecha_fin = ts_todos_ok[-1][:10] if ts_todos_ok else "-"

    return {
        "estacion": estacion,
        "archivo_html": os.path.basename(ruta_html_out),
        "total": total_filas,
        "validas": n_ok,
        "pct_validas": (100.0 * n_ok / max(total_filas, 1)),
        "uniborde": len(ts_uni),
        "alertas": len(ts_alerta),
        "p2p_mm": p2p_mm,
        "w0_med": w0_med,
        "rango_fechas": f"{fecha_ini} → {fecha_fin}",
    }


def generar_dashboard_maestro(meta_estaciones: List[dict], ruta_index: str, origen_csv: str) -> None:
    """Genera index_coordinometros.html con barra lateral para navegar las 10 estaciones."""
    botones_html = []
    for idx, m in enumerate(meta_estaciones):
        active = " active" if idx == 0 else ""
        botones_html.append(
            f"""
            <button class="nav-item{active}" data-src="{html.escape(m['archivo_html'])}" onclick="cargarEstacion(this)">
              <div class="nav-title">
                <span>{html.escape(m['estacion'])}</span>
                <span class="pct">{m['pct_validas']:.1f}%</span>
              </div>
              <div class="nav-sub">
                Δ={m['p2p_mm']:.2f} mm &nbsp;|&nbsp; W0={m['w0_med']:.0f} px &nbsp;|&nbsp; {m['validas']:,} pts
              </div>
              <div class="nav-dates">{html.escape(m['rango_fechas'])}</div>
            </button>
            """
        )

    primera = meta_estaciones[0]["archivo_html"] if meta_estaciones else ""

    doc = f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Series Temporales Coordinómetros — Presa Chanlud (RSA)</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: Segoe UI, Arial, sans-serif; background: #0f172a; color: #e2e8f0; display: flex; height: 100vh; overflow: hidden; }}
  aside {{ width: 290px; background: #1e293b; border-right: 1px solid #334155; display: flex; flex-direction: column; }}
  .brand {{ padding: 14px 16px; border-bottom: 1px solid #334155; }}
  .brand h1 {{ margin: 0; font-size: 16px; color: #f8fafc; }}
  .brand p {{ margin: 4px 0 0 0; font-size: 11px; color: #94a3b8; word-break: break-all; }}
  .nav-list {{ flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 6px; }}
  .nav-item {{ text-align: left; background: #0f172a; color: #e2e8f0; border: 1px solid #334155; border-radius: 8px; padding: 10px 12px; cursor: pointer; transition: 0.15s; }}
  .nav-item:hover {{ border-color: #60a5fa; background: #172554; }}
  .nav-item.active {{ border-color: #3b82f6; background: #1d4ed8; color: #fff; }}
  .nav-title {{ display: flex; justify-content: space-between; font-weight: 700; font-size: 14px; }}
  .pct {{ font-size: 12px; opacity: 0.9; }}
  .nav-sub {{ font-size: 11px; margin-top: 4px; opacity: 0.85; }}
  .nav-dates {{ font-size: 10px; margin-top: 2px; opacity: 0.7; }}
  main {{ flex: 1; display: flex; flex-direction: column; background: #ffffff; }}
  .topbar {{ background: #1e293b; padding: 8px 16px; display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #334155; font-size: 13px; }}
  .topbar a {{ color: #93c5fd; text-decoration: none; font-weight: 600; }}
  .topbar a:hover {{ text-decoration: underline; }}
  iframe {{ flex: 1; width: 100%; border: none; background: #fff; }}
</style>
</head>
<body>
  <aside>
    <div class="brand">
      <h1>Coordinómetros RSA</h1>
      <p>{html.escape(origen_csv)}</p>
    </div>
    <div class="nav-list">
      {''.join(botones_html)}
    </div>
  </aside>
  <main>
    <div class="topbar">
      <span id="tituloEst">Estación activa: <strong>{html.escape(meta_estaciones[0]['estacion']) if meta_estaciones else '-'}</strong></span>
      <a id="linkFull" href="{html.escape(primera)}" target="_blank">Abrir gráfica en pestaña nueva ↗</a>
    </div>
    <iframe id="visor" src="{html.escape(primera)}"></iframe>
  </main>
<script>
  function cargarEstacion(btn) {{
    document.querySelectorAll('.nav-item').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    const src = btn.dataset.src;
    document.getElementById('visor').src = src;
    document.getElementById('linkFull').href = src;
    const nombre = btn.querySelector('.nav-title span').textContent;
    document.getElementById('tituloEst').innerHTML = 'Estación activa: <strong>' + nombre + '</strong>';
  }}
</script>
</body>
</html>
"""
    with open(ruta_index, "w", encoding="utf-8") as f:
        f.write(doc)


def asistente_interactivo() -> argparse.Namespace:
    print("============================================================")
    print("  VISUALIZADOR INTERACTIVO DE SERIES [mm] — RSA")
    print("============================================================\n")

    origen = input(f"Carpeta de resultados CSV [{RESULTADOS_DEFECTO}]: ").strip().strip('"')
    if not origen:
        origen = RESULTADOS_DEFECTO

    estacion = input("Estación específica (ej. IZQ-N1-X) [Enter = TODAS]: ").strip().upper() or None
    anio = input("Año específico (ej. 2024) [Enter = SERIE COMPLETA]: ").strip() or None
    vent_str = input("Ventana de media móvil en horas [24]: ").strip()
    try:
        ventana = float(vent_str) if vent_str else 24.0
    except ValueError:
        ventana = 24.0

    return argparse.Namespace(
        origen=origen,
        salida=None,
        estacion=estacion,
        anio=anio,
        ventana_horas=ventana,
        no_abrir=False,
    )


def main() -> int:
    if len(sys.argv) == 1:
        args = asistente_interactivo()
    else:
        parser = argparse.ArgumentParser(
            description="Genera gráficas HTML interactivas offline de desplazamiento [mm] por estación."
        )
        parser.add_argument("--origen", default=RESULTADOS_DEFECTO, help="Carpeta raíz de resultados CSV.")
        parser.add_argument("--salida", default=None, help="Carpeta de salida para HTML (defecto: <origen>/Graficas).")
        parser.add_argument("--estacion", default=None, help="Filtrar una estación (ej. DER-N3-X).")
        parser.add_argument("--anio", default=None, help="Filtrar un año (ej. 2024).")
        parser.add_argument(
            "--ventana-horas",
            type=float,
            default=24.0,
            help="Ventana en horas para la curva de media móvil (0 para desactivar, defecto: 24).",
        )
        parser.add_argument("--no-abrir", action="store_true", help="No abrir automáticamente en el navegador.")
        args = parser.parse_args()

    origen = os.path.abspath(args.origen)
    salida = os.path.abspath(args.salida) if args.salida else os.path.join(origen, "Graficas")

    if not os.path.isdir(origen):
        print(f"[ERROR] No existe la carpeta de resultados: {origen}")
        return 1

    csvs = descubrir_csv_estaciones(origen, filtro_estacion=args.estacion, filtro_anio=args.anio)
    if not csvs:
        print(f"[AVISO] No se encontraron archivos CSV en: {origen}")
        return 0

    os.makedirs(salida, exist_ok=True)
    t0 = time.perf_counter()

    # Guardar una única copia local de plotly.min.js para funcionamiento 100% offline
    ruta_js = os.path.join(salida, "plotly.min.js")
    if not os.path.isfile(ruta_js):
        with open(ruta_js, "w", encoding="utf-8") as f:
            f.write(get_plotlyjs())

    print(f"\nGenerando gráficas interactivas ({len(csvs)} estaciones) en: {salida}\n")
    metas: List[dict] = []
    for _, est, ruta_csv in csvs:
        sufijo = f"_{args.anio}" if args.anio else ""
        ruta_html = os.path.join(salida, f"{est}{sufijo}.html")
        meta = generar_grafica_estacion(
            estacion=est,
            ruta_csv=ruta_csv,
            ruta_html_out=ruta_html,
            ventana_horas=args.ventana_horas,
            anio=args.anio,
            eventos_est=_cargar_eventos_estacion(origen, est),
        )
        metas.append(meta)
        print(
            f"  [OK] {est:<10} | {meta['validas']:>6,} pts ({meta['pct_validas']:>5.1f}%) | "
            f"Δp2p={meta['p2p_mm']:>6.2f} mm | {meta['rango_fechas']}"
        )

    ruta_index = os.path.join(salida, "index_coordinometros.html")
    generar_dashboard_maestro(metas, ruta_index, origen)

    dt = time.perf_counter() - t0
    print("\n============================================================")
    print(f"  VISUALIZADOR GENERADO en {dt:.2f} s")
    print(f"  Dashboard: {ruta_index}")
    print("============================================================")

    if not args.no_abrir:
        webbrowser.open(f"file:///{ruta_index.replace(os.sep, '/')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
