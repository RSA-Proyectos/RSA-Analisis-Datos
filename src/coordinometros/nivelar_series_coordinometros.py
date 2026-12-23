#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nivelador de series temporales de coordinómetros ópticos (Capa 2 — RSA).

A partir de los CSV consolidados generados por analizar_series_coordinometros.py (Capa 1),
el registro de calibraciones confirmadas (Calibraciones/referencia_calibracion_estaciones.json)
y la serie horaria de niveles del embalse (Niveles Chanlud 2019-2026.csv):

  1. Enmascara episodios de colapso óptico severo (W fuera de [120, 280] px) en la curva
     nivelada sin alterar las mediciones crudas ni crear falsas épocas de mantenimiento.
  2. Auto-detecta o lee el catálogo editable `eventos_mantenimiento.csv` con los saltos
     de mantenimiento y brechas largas de cada estación.
  3. Nivela épocas mediante:
       - MEDIANA_24H : saltos cortos (<= 120 h), con descuento elástico HS si dt > 12 h.
       - HS_EMBALSE  : brechas largas (> 120 h), mediante regresión conjunta robusta (Huber)
                       Hidrostática-Estacional (sin deriva lineal colineal en la brecha).
       - OFFSET_MANUAL / IGNORAR: overrides editables por el usuario en el CSV de eventos.
  4. Añade 5 columnas derivadas al final de *_serie_completa.csv y *_YYYY.csv
     (nivel_embalse_m, id_epoca, offset_tara_mm, calidad_nivelacion, desplazamiento_nivelado_mm)
     manteniendo intactas todas las columnas ópticas crudas de la Capa 1.
  5. Genera `modelo_hs_estaciones.csv` con la respuesta estructural hidrostática y térmica
     de cada coordinómetro.
"""

import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import numpy as np

RESULTADOS_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Resultados"
NIVELES_DEFECTO = r"E:\Datos Presa Chanlud\Niveles embalse\Niveles Chanlud 2019-2026.csv"
CALIBRACIONES_JSON_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Calibraciones\referencia_calibracion_estaciones.json"

CAMPOS_CAPA1 = [
    "timestamp",
    "archivo",
    "anio",
    "estado",
    "modo",
    "x_izq",
    "x_der",
    "x_centro_px",
    "ancho_px",
    "pendiente_px_100",
    "sigma_borde_px",
    "filas_validas_pct",
    "contraste_rel",
    "motivo_rechazo",
    "w0_tramo_px",
    "alerta_ancho",
    "x_unificado_px",
    "posicion_mm",
    "desplazamiento_mm",
]

CAMPOS_CAPA2 = [
    "nivel_embalse_m",
    "id_epoca",
    "offset_tara_mm",
    "calidad_nivelacion",
    "desplazamiento_nivelado_mm",
]

CAMPOS_EVENTOS = [
    "id_evento",
    "estacion",
    "timestamp_antes",
    "timestamp_despues",
    "brecha_horas",
    "tipo_evento",
    "metodo",
    "salto_bruto_mm",
    "ajuste_modelo_mm",
    "offset_tara_mm",
    "incertidumbre_mm",
    "nota",
]

# Rango físico de referencia del embalse Chanlud para normalización de polinomio HS
H_NORM_MIN = 6.5
H_NORM_MAX = 38.0
OMEGA_ANUAL = 2.0 * math.pi / 365.25


def _parsear_float(val: Optional[str]) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _fmt_float(val: Optional[float], dec: int = 4) -> str:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return ""
    return f"{val:.{dec}f}"


def _parsear_iso_epoch(ts_str: str) -> Optional[float]:
    if not ts_str:
        return None
    try:
        return datetime.fromisoformat(ts_str.strip()).timestamp()
    except Exception:
        return None


def cargar_niveles_embalse(ruta_csv: str) -> Tuple[np.ndarray, np.ndarray]:
    """Carga el archivo horario de niveles de embalse (separado por ';')."""
    if not ruta_csv or not os.path.isfile(ruta_csv):
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    ts_list: List[float] = []
    val_list: List[float] = []
    with open(ruta_csv, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split(";")
            if len(parts) < 3:
                continue
            try:
                dt = datetime.strptime(parts[1].strip(), "%d/%m/%Y %H:%M:%S")
                if dt.year < 2021:
                    continue
                v = float(parts[2].strip().replace(",", "."))
                ts_list.append(dt.timestamp())
                val_list.append(v)
            except Exception:
                continue

    if not ts_list:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)

    ts_arr = np.asarray(ts_list, dtype=np.float64)
    val_arr = np.asarray(val_list, dtype=np.float64)
    order = np.argsort(ts_arr)
    return ts_arr[order], val_arr[order]


def interpolar_niveles(
    ts_query: np.ndarray,
    ts_niv: np.ndarray,
    val_niv: np.ndarray,
) -> np.ndarray:
    """Interpola linealmente niveles de embalse; devuelve NaN fuera de cobertura."""
    out = np.full(ts_query.shape, np.nan, dtype=np.float64)
    if ts_niv.size == 0 or ts_query.size == 0:
        return out
    mask = np.isfinite(ts_query) & (ts_query >= ts_niv[0] - 86400.0) & (ts_query <= ts_niv[-1] + 86400.0)
    if np.any(mask):
        out[mask] = np.interp(ts_query[mask], ts_niv, val_niv)
    return out


def cargar_referencia_calibraciones(ruta_json: str) -> Dict[str, dict]:
    if not ruta_json or not os.path.isfile(ruta_json):
        return {}
    try:
        with open(ruta_json, "r", encoding="utf-8") as f:
            data = json.load(f)
        est = data.get("estaciones", {})
        return est if isinstance(est, dict) else {}
    except Exception:
        return {}


def _es_optica_severa(fila: dict, w_min_optica: float, w_max_optica: float) -> bool:
    """Detecta colapso óptico bilateral severo (ej. W=65 px o W=294 px)."""
    if fila.get("estado") != "OK":
        return False
    if fila.get("modo") != "AMBOS":
        return False
    w = _parsear_float(fila.get("ancho_px"))
    if w is None:
        return False
    return w < w_min_optica or w > w_max_optica


def _mediana_y_mad(vals: np.ndarray) -> Tuple[float, float]:
    med = float(np.median(vals))
    mad = float(1.4826 * np.median(np.abs(vals - med)))
    return med, mad


def _ventana_tiempo_valores(
    ts_arr: np.ndarray,
    y_arr: np.ndarray,
    idx_centro: int,
    hacia_atras: bool,
    horas: float = 24.0,
    min_pts: int = 3,
    max_pts_fallback: int = 8,
) -> Tuple[np.ndarray, np.ndarray]:
    """Extrae subarreglo de (ts, y) en una ventana de `horas` antes o después de idx_centro."""
    n = ts_arr.size
    if n == 0:
        return np.array([]), np.array([])
    t0 = ts_arr[idx_centro]
    dt_seg = horas * 3600.0
    if hacia_atras:
        j0 = int(np.searchsorted(ts_arr, t0 - dt_seg, side="left"))
        j1 = idx_centro + 1
        if j1 - j0 < min_pts:
            j0 = max(0, idx_centro - max_pts_fallback + 1)
        return ts_arr[j0:j1], y_arr[j0:j1]
    else:
        j0 = idx_centro
        j1 = int(np.searchsorted(ts_arr, t0 + dt_seg, side="right"))
        if j1 - j0 < min_pts:
            j1 = min(n, idx_centro + max_pts_fallback)
        return ts_arr[j0:j1], y_arr[j0:j1]


def detectar_eventos_estacion(
    estacion: str,
    filas: List[dict],
    ref_cal_est: Optional[dict],
    tiene_niveles: bool,
    w_min_optica: float = 120.0,
    w_max_optica: float = 280.0,
    umbral_salto_mm: float = 0.30,
    umbral_brecha_dias: float = 14.0,
    max_horas_local: float = 120.0,
) -> List[dict]:
    """Auto-detecta saltos abruptos y brechas largas sobre filas limpias (no OPTICA_SEVERA)."""
    ts_list: List[float] = []
    ts_str_list: List[str] = []
    y_list: List[float] = []

    for r in filas:
        if r.get("estado") != "OK" or _es_optica_severa(r, w_min_optica, w_max_optica):
            continue
        y = _parsear_float(r.get("desplazamiento_mm"))
        t = _parsear_iso_epoch(r.get("timestamp", ""))
        if y is None or t is None:
            continue
        ts_list.append(t)
        ts_str_list.append(r["timestamp"])
        y_list.append(y)

    if len(y_list) < 10:
        return []

    ts_arr = np.asarray(ts_list, dtype=np.float64)
    y_arr = np.asarray(y_list, dtype=np.float64)
    n = y_arr.size

    fecha_cal_confirmada = None
    if ref_cal_est and ref_cal_est.get("requirio_reajuste_mecanico"):
        fecha_cal_confirmada = ref_cal_est.get("fecha_efectiva_evento_calibracion")

    eventos: List[dict] = []
    ultimo_idx_ev = -100

    for i in range(1, n):
        if i - ultimo_idx_ev < 5:
            continue

        dt_h = (ts_arr[i] - ts_arr[i - 1]) / 3600.0
        dy_inst = abs(y_arr[i] - y_arr[i - 1])

        es_brecha_larga = dt_h >= (umbral_brecha_dias * 24.0)
        if not es_brecha_larga and dy_inst < (0.75 * umbral_salto_mm):
            continue

        _, y_pre = _ventana_tiempo_valores(ts_arr, y_arr, i - 1, hacia_atras=True, horas=24.0)
        _, y_post = _ventana_tiempo_valores(ts_arr, y_arr, i, hacia_atras=False, horas=24.0)
        if y_pre.size < 2 or y_post.size < 2:
            continue

        med_pre, mad_pre = _mediana_y_mad(y_pre)
        med_post, mad_post = _mediana_y_mad(y_post)
        # Evitar falsos eventos en tramos caóticos (oscilación frame a frame > 0.25 mm)
        if mad_pre > 0.25 or mad_post > 0.25:
            continue
        salto = med_post - med_pre

        if not es_brecha_larga and abs(salto) < umbral_salto_mm:
            continue
        if es_brecha_larga and abs(salto) < 0.12:
            continue

        ts_pre_s = ts_str_list[i - 1]
        ts_post_s = ts_str_list[i]

        es_cal_conf = bool(
            fecha_cal_confirmada
            and (ts_pre_s.startswith(fecha_cal_confirmada) or ts_post_s.startswith(fecha_cal_confirmada))
        )

        if es_cal_conf:
            tipo = "CALIBRACION_CONFIRMADA"
            nota = f"Campaña de calibración confirmada ({fecha_cal_confirmada})"
        elif dt_h > max_horas_local:
            tipo = "BRECHA_LARGA"
            nota = f"Brecha de {dt_h / 24.0:.1f} días"
        else:
            tipo = "MANTENIMIENTO_CORTO"
            nota = "Salto abrupto detectado automáticamente"

        if dt_h <= max_horas_local:
            metodo = "MEDIANA_24H"
        else:
            metodo = "HS_EMBALSE" if tiene_niveles else "SIN_EMPALME"

        incert = math.hypot(mad_pre, mad_post)
        eventos.append(
            {
                "id_evento": f"{estacion}_E{len(eventos) + 1:02d}",
                "estacion": estacion,
                "timestamp_antes": ts_pre_s,
                "timestamp_despues": ts_post_s,
                "brecha_horas": f"{dt_h:.1f}",
                "tipo_evento": tipo,
                "metodo": metodo,
                "salto_bruto_mm": f"{salto:.4f}",
                "ajuste_modelo_mm": "0.0000",
                "offset_tara_mm": f"{salto:.4f}" if metodo == "MEDIANA_24H" else "",
                "incertidumbre_mm": f"{incert:.4f}",
                "nota": nota,
            }
        )
        ultimo_idx_ev = i

    return eventos


def _construir_matriz_fisica_hs(ts_arr: np.ndarray, h_arr: np.ndarray) -> np.ndarray:
    """Construye los 7 regresores físicos reversibles (hidrostático cúbico + 2 armónicos anuales)."""
    z = np.clip((h_arr - H_NORM_MIN) / max(1.0, H_NORM_MAX - H_NORM_MIN), -0.2, 1.3)
    # Días desde 2022-01-01 para fase estacional consistente entre estaciones
    t_dias = (ts_arr - 1640995200.0) / 86400.0
    ang = OMEGA_ANUAL * t_dias
    return np.column_stack(
        [
            z,
            z ** 2,
            z ** 3,
            np.cos(ang),
            np.sin(ang),
            np.cos(2.0 * ang),
            np.sin(2.0 * ang),
        ]
    )


def ajustar_hs_conjunto_robusto(
    ts_arr: np.ndarray,
    h_arr: np.ndarray,
    y_arr: np.ndarray,
    super_epocas: np.ndarray,
    n_super: int,
    n_iter: int = 8,
) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], dict]:
    """
    Ajusta por mínimos cuadrados robustos (Huber IRLS) el modelo conjunto:
      y(t) = X_fisica(H, t) @ beta_fis + sum_{m=1..M} tau_m * I(super_epoca == m)
    Sin término lineal libre de tiempo para evitar colinealidad con saltos de brecha larga.

    Retorna (beta_fisica[7], taus[n_super], metricas_dict).
    """
    mask = np.isfinite(ts_arr) & np.isfinite(h_arr) & np.isfinite(y_arr)
    if int(np.sum(mask)) < 80:
        return None, None, {}

    tm = ts_arr[mask]
    hm = h_arr[mask]
    ym = y_arr[mask]
    sm = super_epocas[mask]

    X_fis = _construir_matriz_fisica_hs(tm, hm)
    n_obs = tm.size
    n_fis = X_fis.shape[1]

    # Indicadoras de super-época (0..n_super-1)
    X_ep = np.zeros((n_obs, n_super), dtype=np.float64)
    for m in range(n_super):
        X_ep[:, m] = (sm == m).astype(np.float64)

    # Evitar columnas vacías si alguna super-época no tuvo datos finitos
    ep_activas = np.where(np.sum(X_ep, axis=0) > 0)[0]
    if ep_activas.size == 0:
        return None, None, {}

    X = np.hstack([X_fis, X_ep[:, ep_activas]])
    p = X.shape[1]

    # Pequeña regularización ridge únicamente en regresores físicos (no en las taras tau_m)
    reg = np.zeros((p, p), dtype=np.float64)
    for k in range(n_fis):
        reg[k, k] = 1e-3 if k < 3 else 1e-4

    w = np.ones(n_obs, dtype=np.float64)
    coef = np.zeros(p, dtype=np.float64)

    for _ in range(n_iter):
        Xw = X * w[:, None]
        A = Xw.T @ X + reg
        b = Xw.T @ ym
        try:
            coef = np.linalg.solve(A, b)
        except np.linalg.LinAlgError:
            coef, *_ = np.linalg.lstsq(A, b, rcond=None)
        resid = ym - (X @ coef)
        sigma = float(1.4826 * np.median(np.abs(resid)))
        if sigma < 1e-6:
            break
        delta = 1.345 * sigma
        abs_r = np.abs(resid)
        w = np.where(abs_r <= delta, 1.0, delta / np.maximum(abs_r, 1e-12))

    beta_fis = coef[:n_fis]
    taus_activas = coef[n_fis:]
    taus = np.full(n_super, np.nan, dtype=np.float64)
    for idx_pos, m in enumerate(ep_activas):
        taus[m] = taus_activas[idx_pos]

    # Rellenar super-épocas vacías por arrastre si las hubiera
    for m in range(n_super):
        if not np.isfinite(taus[m]):
            taus[m] = taus[m - 1] if m > 0 and np.isfinite(taus[m - 1]) else 0.0

    # Métricas sobre la serie ya nivelada (ym - tau_m)
    y_sin_tara = ym - taus[sm]
    y_hat_fis = X_fis @ beta_fis
    # Centrar ambos para evaluar R2/RMSE de la componente física pura
    y_sin_tara_c = y_sin_tara - np.mean(y_sin_tara)
    y_hat_c = y_hat_fis - np.mean(y_hat_fis)
    resid_final = y_sin_tara_c - y_hat_c
    rmse = float(np.sqrt(np.mean(resid_final ** 2)))
    var_y = float(np.var(y_sin_tara_c))
    r2 = 1.0 - (rmse ** 2 / max(var_y, 1e-12)) if var_y > 1e-10 else 0.0

    corr_h = float(np.corrcoef(hm, y_sin_tara)[0, 1]) if np.std(hm) > 1e-6 and np.std(y_sin_tara) > 1e-6 else 0.0

    # Sensibilidad hidrostática entre H=25 m y H=35 m (manteniendo estación fija)
    z25 = (25.0 - H_NORM_MIN) / (H_NORM_MAX - H_NORM_MIN)
    z35 = (35.0 - H_NORM_MIN) / (H_NORM_MAX - H_NORM_MIN)
    sens_10m = float(
        beta_fis[0] * (z35 - z25)
        + beta_fis[1] * (z35 ** 2 - z25 ** 2)
        + beta_fis[2] * (z35 ** 3 - z25 ** 3)
    )
    amp_termica = float(2.0 * math.hypot(beta_fis[3], beta_fis[4]))

    metricas = {
        "n_validos_hs": int(n_obs),
        "corr_embalse": corr_h,
        "sensibilidad_mm_10m": sens_10m,
        "amplitud_termica_anual_mm": amp_termica,
        "R2_HS": r2,
        "RMSE_mm": rmse,
    }
    return beta_fis, taus, metricas


def nivelar_estacion(
    estacion: str,
    filas: List[dict],
    eventos_est: List[dict],
    ts_niv: np.ndarray,
    val_niv: np.ndarray,
    w_min_optica: float = 120.0,
    w_max_optica: float = 280.0,
) -> Tuple[List[dict], List[dict], dict]:
    """
    Aplica la nivelación Capa 2 a todas las filas de una estación usando `eventos_est`.
    Retorna (filas_enriquecidas, eventos_actualizados, resumen_hs).
    """
    n = len(filas)
    ts_all = np.array([_parsear_iso_epoch(r.get("timestamp", "")) or np.nan for r in filas], dtype=np.float64)
    h_all = interpolar_niveles(ts_all, ts_niv, val_niv)
    y_all = np.array([_parsear_float(r.get("desplazamiento_mm")) if r.get("estado") == "OK" else np.nan for r in filas], dtype=np.float64)
    opt_sev = np.array([_es_optica_severa(r, w_min_optica, w_max_optica) for r in filas], dtype=bool)
    valido_limpio = np.isfinite(ts_all) & np.isfinite(y_all) & (~opt_sev)

    # Ordenar eventos activos cronológicamente por timestamp_despues
    eventos_ord = sorted(eventos_est, key=lambda e: e.get("timestamp_despues", ""))
    eventos_activos = [e for e in eventos_ord if e.get("metodo", "").upper() != "IGNORAR"]

    # Asignar id_epoca (1..E) a cada fila según timestamp_despues de los eventos activos
    cortes_ts = [(_parsear_iso_epoch(e["timestamp_despues"]) or float("inf")) for e in eventos_activos]
    epocas = np.ones(n, dtype=np.int32)
    for k, t_corte in enumerate(cortes_ts, start=1):
        epocas[ts_all >= t_corte] = k + 1
    n_epocas = len(eventos_activos) + 1

    # Helper para calcular salto local MEDIANA_24H entre época e y época e+1
    def _calcular_salto_local(ev_idx: int, beta_fis: Optional[np.ndarray] = None) -> Tuple[float, float, float]:
        ep_pre = ev_idx + 1
        ep_post = ev_idx + 2
        m_pre = valido_limpio & (epocas == ep_pre)
        m_post = valido_limpio & (epocas == ep_post)
        if not np.any(m_pre) or not np.any(m_post):
            return 0.0, 0.0, 0.0

        t_pre_arr, y_pre_arr, h_pre_arr = ts_all[m_pre], y_all[m_pre], h_all[m_pre]
        t_post_arr, y_post_arr, h_post_arr = ts_all[m_post], y_all[m_post], h_all[m_post]

        t_w_pre, y_w_pre = _ventana_tiempo_valores(t_pre_arr, y_pre_arr, t_pre_arr.size - 1, hacia_atras=True, horas=24.0)
        t_w_post, y_w_post = _ventana_tiempo_valores(t_post_arr, y_post_arr, 0, hacia_atras=False, horas=24.0)

        med_pre, mad_pre = _mediana_y_mad(y_w_pre)
        med_post, mad_post = _mediana_y_mad(y_w_post)
        salto_bruto = med_post - med_pre
        incert = math.hypot(mad_pre, mad_post)

        ajuste_hs = 0.0
        dt_h = (t_post_arr[0] - t_pre_arr[-1]) / 3600.0
        if beta_fis is not None and dt_h > 12.0:
            # Descontar variación elástica/estacional del modelo HS durante el gap de 1-5 días
            h_w_pre = interpolar_niveles(t_w_pre, ts_niv, val_niv)
            h_w_post = interpolar_niveles(t_w_post, ts_niv, val_niv)
            if np.all(np.isfinite(h_w_pre)) and np.all(np.isfinite(h_w_post)):
                pred_pre = float(np.median(_construir_matriz_fisica_hs(t_w_pre, h_w_pre) @ beta_fis))
                pred_post = float(np.median(_construir_matriz_fisica_hs(t_w_post, h_w_post) @ beta_fis))
                ajuste_hs = pred_post - pred_pre

        return salto_bruto, ajuste_hs, incert

    # Iteración 1 y 2 (paso 1 estima saltos locales puros -> ajusta HS conjunto -> paso 2 refina gaps de 1-5 días con HS)
    beta_fis: Optional[np.ndarray] = None
    metricas_hs: dict = {}
    offsets_por_evento = [0.0] * len(eventos_activos)
    calidad_epoca = ["OK"] * n_epocas

    for pasada in range(2):
        # Construir super-épocas (solo se cortan en eventos HS_EMBALSE o SIN_EMPALME)
        super_ep = np.zeros(n, dtype=np.int32)
        super_actual = 0
        offset_local_acum = np.zeros(n_epocas, dtype=np.float64)

        for idx_ev, ev in enumerate(eventos_activos):
            metodo = ev.get("metodo", "MEDIANA_24H").upper()
            if metodo == "MEDIANA_24H":
                salto_bruto, ajuste_hs, incert = _calcular_salto_local(idx_ev, beta_fis=beta_fis)
                off_ev = salto_bruto - ajuste_hs
                offsets_por_evento[idx_ev] = off_ev
                ev["salto_bruto_mm"] = f"{salto_bruto:.4f}"
                ev["ajuste_modelo_mm"] = f"{ajuste_hs:.4f}"
                ev["offset_tara_mm"] = f"{off_ev:.4f}"
                ev["incertidumbre_mm"] = f"{incert:.4f}"
                offset_local_acum[idx_ev + 1 :] += off_ev
            elif metodo == "OFFSET_MANUAL":
                off_man = _parsear_float(ev.get("offset_tara_mm")) or 0.0
                offsets_por_evento[idx_ev] = off_man
                offset_local_acum[idx_ev + 1 :] += off_man
            elif metodo in {"HS_EMBALSE", "SIN_EMPALME"}:
                super_actual += 1
                if metodo == "HS_EMBALSE":
                    calidad_epoca[idx_ev + 1] = "EMPALME_HS"
            super_ep[epocas == (idx_ev + 2)] = super_actual

        # Asegurar asignación correcta de super_ep para todas las épocas
        ep_a_super = [0] * n_epocas
        s_curr = 0
        for idx_ev, ev in enumerate(eventos_activos):
            if ev.get("metodo", "").upper() in {"HS_EMBALSE", "SIN_EMPALME"}:
                s_curr += 1
            ep_a_super[idx_ev + 1] = s_curr
        for e_id in range(1, n_epocas + 1):
            super_ep[epocas == e_id] = ep_a_super[e_id - 1]
        n_super = s_curr + 1

        # Serie con saltos locales ya unidos para ajustar HS conjunto sobre las super-épocas
        y_pre_hs = y_all - offset_local_acum[epocas - 1]
        beta_fis, taus, metricas_hs = ajustar_hs_conjunto_robusto(
            ts_all[valido_limpio],
            h_all[valido_limpio],
            y_pre_hs[valido_limpio],
            super_ep[valido_limpio],
            n_super=n_super,
        )

        # Asignar offsets de los eventos HS_EMBALSE
        if taus is not None:
            for idx_ev, ev in enumerate(eventos_activos):
                if ev.get("metodo", "").upper() == "HS_EMBALSE":
                    s_pre = ep_a_super[idx_ev]
                    s_post = ep_a_super[idx_ev + 1]
                    salto_bruto, _, _ = _calcular_salto_local(idx_ev, beta_fis=None)
                    off_hs = float(taus[s_post] - taus[s_pre])
                    ajuste_mod = salto_bruto - off_hs
                    offsets_por_evento[idx_ev] = off_hs
                    ev["salto_bruto_mm"] = f"{salto_bruto:.4f}"
                    ev["ajuste_modelo_mm"] = f"{ajuste_mod:.4f}"
                    ev["offset_tara_mm"] = f"{off_hs:.4f}"
                    ev["incertidumbre_mm"] = f"{metricas_hs.get('RMSE_mm', 0.0):.4f}"

        if beta_fis is None:
            break

    # Acumular offset final por época (1..n_epocas)
    offset_total_epoca = np.zeros(n_epocas, dtype=np.float64)
    for idx_ev, ev in enumerate(eventos_activos):
        metodo = ev.get("metodo", "").upper()
        if metodo == "SIN_EMPALME":
            continue
        offset_total_epoca[idx_ev + 1 :] += offsets_por_evento[idx_ev]

    # Calcular desplazamiento_nivelado_mm partiendo de 0.0000 en el primer dato válido limpio
    base_niv: Optional[float] = None
    for i, r in enumerate(filas):
        ep = int(epocas[i])
        off_i = float(offset_total_epoca[ep - 1])
        r["nivel_embalse_m"] = _fmt_float(float(h_all[i]), 3) if np.isfinite(h_all[i]) else ""
        r["id_epoca"] = str(ep)
        r["offset_tara_mm"] = _fmt_float(off_i, 4)

        if r.get("estado") != "OK":
            r["calidad_nivelacion"] = "INVALIDA"
            r["desplazamiento_nivelado_mm"] = ""
            continue

        if opt_sev[i]:
            r["calidad_nivelacion"] = "OPTICA_SEVERA"
            r["desplazamiento_nivelado_mm"] = ""
            continue

        if not np.isfinite(y_all[i]):
            r["calidad_nivelacion"] = "INVALIDA"
            r["desplazamiento_nivelado_mm"] = ""
            continue

        y_corr = float(y_all[i]) - off_i
        if base_niv is None:
            base_niv = y_corr
        r["calidad_nivelacion"] = calidad_epoca[ep - 1]
        r["desplazamiento_nivelado_mm"] = _fmt_float(y_corr - base_niv, 4)

    # Calcular rango p2p antes vs después para el resumen
    y_crudo_val = y_all[valido_limpio]
    y_niv_val = np.array(
        [_parsear_float(r["desplazamiento_nivelado_mm"]) for r in filas if r["desplazamiento_nivelado_mm"]],
        dtype=np.float64,
    )
    p2p_crudo = float(np.ptp(y_crudo_val)) if y_crudo_val.size else 0.0
    p2p_niv = float(np.ptp(y_niv_val)) if y_niv_val.size else 0.0

    resumen_hs = {
        "estacion": estacion,
        "n_validos_hs": metricas_hs.get("n_validos_hs", int(np.sum(valido_limpio))),
        "n_optica_severa": int(np.sum(opt_sev)),
        "n_epocas": n_epocas,
        "n_eventos_aplicados": len(eventos_activos),
        "p2p_crudo_mm": f"{p2p_crudo:.3f}",
        "p2p_nivelado_mm": f"{p2p_niv:.3f}",
        "corr_embalse": _fmt_float(metricas_hs.get("corr_embalse"), 3),
        "sensibilidad_mm_10m": _fmt_float(metricas_hs.get("sensibilidad_mm_10m"), 4),
        "amplitud_termica_anual_mm": _fmt_float(metricas_hs.get("amplitud_termica_anual_mm"), 4),
        "R2_HS": _fmt_float(metricas_hs.get("R2_HS"), 3),
        "RMSE_mm": _fmt_float(metricas_hs.get("RMSE_mm"), 4),
    }
    return filas, eventos_ord, resumen_hs


def _escribir_csv_enriquecido(ruta: str, filas: List[dict]) -> None:
    campos = CAMPOS_CAPA1 + CAMPOS_CAPA2
    with open(ruta, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)


def cargar_catalogo_eventos(ruta_eventos: str) -> Dict[str, List[dict]]:
    por_est: Dict[str, List[dict]] = {}
    if not os.path.isfile(ruta_eventos):
        return por_est
    with open(ruta_eventos, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            est = (row.get("estacion") or "").strip().upper()
            if est:
                por_est.setdefault(est, []).append(row)
    return por_est


def ejecutar_nivelacion(
    dir_resultados: str,
    ruta_niveles: str,
    ruta_calibraciones: str,
    filtro_estacion: Optional[str] = None,
    regenerar_eventos: bool = False,
    umbral_salto_mm: float = 0.30,
    w_min_optica: float = 120.0,
    w_max_optica: float = 280.0,
) -> int:
    if not os.path.isdir(dir_resultados):
        print(f"[ERROR] No existe la carpeta de resultados: {dir_resultados}")
        return 1

    t0 = time.perf_counter()
    print("============================================================")
    print("  NIVELACIÓN DE SERIES DE COORDINÓMETROS (CAPA 2 — HS/TARA) ")
    print("============================================================")
    print(f"Resultados    : {dir_resultados}")
    print(f"Embalse       : {ruta_niveles}")
    print(f"Calibraciones : {ruta_calibraciones}")

    ts_niv, val_niv = cargar_niveles_embalse(ruta_niveles)
    tiene_niveles = ts_niv.size > 0
    if tiene_niveles:
        print(f"Niveles carga : {ts_niv.size:,} registros horarios ({val_niv.min():.2f}–{val_niv.max():.2f} m)")
    else:
        print("[AVISO] No se cargaron niveles de embalse; brechas largas quedarán SIN_EMPALME.")

    refs_cal = cargar_referencia_calibraciones(ruta_calibraciones)
    ruta_eventos = os.path.join(dir_resultados, "eventos_mantenimiento.csv")
    eventos_existentes = {} if regenerar_eventos else cargar_catalogo_eventos(ruta_eventos)
    usar_catalogo_previo = (not regenerar_eventos) and os.path.isfile(ruta_eventos)
    print(f"Catálogo ev.  : {'Reutilizando existente' if usar_catalogo_previo else 'Auto-detección nueva'}\n")

    todos_eventos: List[dict] = []
    resumen_hs_lista: List[dict] = []

    for lado in ("DER", "IZQ"):
        dir_lado = os.path.join(dir_resultados, lado)
        if not os.path.isdir(dir_lado):
            continue
        for est in sorted(os.listdir(dir_lado)):
            if filtro_estacion and est.upper() != filtro_estacion.upper():
                if est in eventos_existentes:
                    todos_eventos.extend(eventos_existentes[est])
                continue
            dir_est = os.path.join(dir_lado, est)
            ruta_serie = os.path.join(dir_est, f"{est}_serie_completa.csv")
            if not os.path.isfile(ruta_serie):
                continue

            with open(ruta_serie, "r", encoding="utf-8-sig", newline="") as f:
                filas = list(csv.DictReader(f))
            filas.sort(key=lambda r: (r.get("timestamp", ""), r.get("archivo", "")))

            if usar_catalogo_previo:
                ev_est = eventos_existentes.get(est, [])
            else:
                ev_est = detectar_eventos_estacion(
                    estacion=est,
                    filas=filas,
                    ref_cal_est=refs_cal.get(est),
                    tiene_niveles=tiene_niveles,
                    w_min_optica=w_min_optica,
                    w_max_optica=w_max_optica,
                    umbral_salto_mm=umbral_salto_mm,
                )

            filas, ev_actualizados, res_hs = nivelar_estacion(
                estacion=est,
                filas=filas,
                eventos_est=ev_est,
                ts_niv=ts_niv,
                val_niv=val_niv,
                w_min_optica=w_min_optica,
                w_max_optica=w_max_optica,
            )

            # Guardar serie completa y anuales enriquecidos
            _escribir_csv_enriquecido(ruta_serie, filas)
            por_anio: Dict[str, List[dict]] = {}
            for r in filas:
                y = r.get("anio") or (r.get("timestamp", "")[:4]) or "SIN_ANIO"
                por_anio.setdefault(y, []).append(r)
            for y, filas_y in sorted(por_anio.items()):
                _escribir_csv_enriquecido(os.path.join(dir_est, f"{est}_{y}.csv"), filas_y)

            todos_eventos.extend(ev_actualizados)
            resumen_hs_lista.append(res_hs)

            print(
                f"  [OK] {est:<9} | épocas={res_hs['n_epocas']:>2} | opt_sev={res_hs['n_optica_severa']:>4} "
                f"| p2p: {res_hs['p2p_crudo_mm']}->{res_hs['p2p_nivelado_mm']} mm "
                f"| corr(H)={res_hs['corr_embalse']:>6} | R2={res_hs['R2_HS']:>5} | RMSE={res_hs['RMSE_mm']} mm"
            )

    # Guardar catálogo de eventos (UTF-8 con BOM para abrir directo en Excel)
    with open(ruta_eventos, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS_EVENTOS, extrasaction="ignore")
        w.writeheader()
        w.writerows(todos_eventos)

    # Guardar resumen del modelo HS por estación
    ruta_hs = os.path.join(dir_resultados, "modelo_hs_estaciones.csv")
    if resumen_hs_lista:
        with open(ruta_hs, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(resumen_hs_lista[0].keys()))
            w.writeheader()
            w.writerows(resumen_hs_lista)

    dt = time.perf_counter() - t0
    print(f"\n[OK] Nivelación completada en {dt:.2f} s.")
    print(f"  Catálogo de eventos : {ruta_eventos} ({len(todos_eventos)} eventos)")
    print(f"  Modelo HS estaciones: {ruta_hs}")
    print("============================================================")
    return 0


def asistente_interactivo() -> argparse.Namespace:
    print("============================================================")
    print("  NIVELACIÓN DE SERIES DE COORDINÓMETROS (CAPA 2)           ")
    print("============================================================\n")
    salida = input(f"Carpeta de resultados CSV [{RESULTADOS_DEFECTO}]: ").strip().strip('"') or RESULTADOS_DEFECTO
    niveles = input(f"Archivo de niveles de embalse [{NIVELES_DEFECTO}]: ").strip().strip('"') or NIVELES_DEFECTO
    cal = input(f"JSON de calibraciones [{CALIBRACIONES_JSON_DEFECTO}]: ").strip().strip('"') or CALIBRACIONES_JSON_DEFECTO
    estacion = input("Estación específica [Enter = TODAS]: ").strip().upper() or None
    regen_in = input("¿Regenerar catálogo eventos_mantenimiento.csv desde cero? (s/N) [N]: ").strip().lower()
    return argparse.Namespace(
        resultados=salida,
        niveles=niveles,
        calibraciones=cal,
        estacion=estacion,
        regenerar_eventos=regen_in in {"s", "si", "sí", "y", "yes"},
        umbral_salto=0.30,
    )


def main() -> int:
    if len(sys.argv) == 1:
        args = asistente_interactivo()
    else:
        parser = argparse.ArgumentParser(
            description="Nivelación de épocas y modelo HS con embalse para coordinómetros (Capa 2)."
        )
        parser.add_argument("--resultados", default=RESULTADOS_DEFECTO, help="Carpeta de resultados CSV.")
        parser.add_argument("--niveles", default=NIVELES_DEFECTO, help="CSV horario de niveles de embalse.")
        parser.add_argument("--calibraciones", default=CALIBRACIONES_JSON_DEFECTO, help="JSON de referencia de calibraciones.")
        parser.add_argument("--estacion", default=None, help="Filtrar una estación específica.")
        parser.add_argument(
            "--regenerar-eventos",
            action="store_true",
            help="Re-detectar eventos_mantenimiento.csv ignorando ediciones previas.",
        )
        parser.add_argument(
            "--umbral-salto",
            type=float,
            default=0.30,
            help="Umbral en mm para auto-detección de saltos (defecto: 0.30).",
        )
        args = parser.parse_args()

    return ejecutar_nivelacion(
        dir_resultados=os.path.abspath(args.resultados),
        ruta_niveles=os.path.abspath(args.niveles) if args.niveles else "",
        ruta_calibraciones=os.path.abspath(args.calibraciones) if args.calibraciones else "",
        filtro_estacion=args.estacion,
        regenerar_eventos=args.regenerar_eventos,
        umbral_salto_mm=args.umbral_salto,
    )


if __name__ == "__main__":
    sys.exit(main())
