#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Analizador por lotes de series temporales de desplazamiento 1D para coordinómetros ópticos (RSA).

Características principales:
  - Recorre <ORIGEN>/<LADO>/<ESTACION>/<AÑO>/<AÑO-MES>/*.jpg y/o <AÑO>/<AÑO-MES>.zip.
  - Procesamiento paralelo multi-núcleo e incremental (reutiliza filas ya calculadas en CSV).
  - Pasada 1: extracción óptica 1D robusta (detector_cable_1d.py).
  - Pasada 2: calibración de ancho nominal W0 por tramo estable (mediana móvil de fotos AMBOS
    o calibración manual en calibracion_estaciones.json), alerta/rescate por invariante de ancho,
    proyección continua de unibordes (SOLO_IZQ / SOLO_DER) y conversión a milímetros (cable = 2.0 mm).
  - Guardado opcional de paneles de inspección visual en carpetas tmp/ (excluidas por migrador/ZIP):
      ninguna | anomalias | todas.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import json
import os
import re
import sys
import time
import zipfile
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

# Permitir ejecución directa como script o como módulo del paquete coordinometros
RAIZ_REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC_DIR = os.path.join(RAIZ_REPO, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from coordinometros.detector_cable_1d import (  # noqa: E402
    _leer_imagen_unicode,
    analizar_imagen_array,
    analizar_imagen_bytes,
)
from coordinometros.diagnostico_visual import (  # noqa: E402
    generar_panel_diagnostico,
    guardar_imagen_unicode,
)

ORIGEN_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos"
SALIDA_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Resultados"
DIAMETRO_CABLE_MM = 2.0
CARPETAS_EXCLUIDAS = {"tmp", "temp", "inbox", ".git", "__pycache__", "resultados", "data analytics"}
EXTENSIONES_IMG = {".jpg", ".jpeg", ".png"}

RE_ESTANDAR = re.compile(
    r"^(?P<est>[A-Z]{3}-N\d+-[XY])_(?P<y>\d{4})(?P<m>\d{2})(?P<d>\d{2})_(?P<H>\d{2})(?P<M>\d{2})(?P<S>\d{2})(?:_\d+)?\.(?:jpg|jpeg|png)$",
    re.IGNORECASE,
)
RE_LEGACY = re.compile(
    r"^(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[ T_](?P<H>\d{2})[_:](?P<M>\d{2})[_:](?P<S>\d{2})(?:\.\d+)?\.(?:jpg|jpeg|png)$",
    re.IGNORECASE,
)
RE_ESTACION = re.compile(r"^[A-Z]{3}-N\d+-[XY]$", re.IGNORECASE)
RE_ANIO = re.compile(r"^\d{4}$")

CAMPOS_CSV = [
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


def _extraer_timestamp(nombre_archivo: str) -> Tuple[str, str]:
    """Extrae (timestamp_iso, anio) del nombre de la fotografía."""
    m = RE_ESTANDAR.match(nombre_archivo)
    if not m:
        m = RE_LEGACY.match(nombre_archivo)
    if m:
        ts = f"{m.group('y')}-{m.group('m')}-{m.group('d')}T{m.group('H')}:{m.group('M')}:{m.group('S')}"
        return ts, m.group("y")
    return "", ""


def _parsear_float(val: str) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _fmt_float(val: Optional[float], dec: int = 2) -> str:
    if val is None or not np.isfinite(val):
        return ""
    return f"{val:.{dec}f}"


def descubrir_estaciones(
    origen: str,
    filtro_estacion: Optional[str] = None,
    filtro_anio: Optional[str] = None,
) -> Dict[Tuple[str, str], List[dict]]:
    """
    Escanea <ORIGEN>/<LADO>/<ESTACION>/<AÑO>/... y devuelve un diccionario:
      (lado, estacion) -> lista de items {'tipo': 'file'|'zip', 'ruta': ..., 'miembro': ...,
                                          'archivo': ..., 'anio': ..., 'dir_tmp': ...}
    """
    estaciones: Dict[Tuple[str, str], List[dict]] = {}
    est_norm = filtro_estacion.upper().strip() if filtro_estacion else None
    anio_norm = filtro_anio.strip() if filtro_anio else None

    for lado in sorted(os.listdir(origen)):
        ruta_lado = os.path.join(origen, lado)
        if not os.path.isdir(ruta_lado) or lado.lower() in CARPETAS_EXCLUIDAS:
            continue
        if lado.upper() not in {"DER", "IZQ"}:
            continue

        for est in sorted(os.listdir(ruta_lado)):
            ruta_est = os.path.join(ruta_lado, est)
            if not os.path.isdir(ruta_est) or not RE_ESTACION.match(est):
                continue
            est_up = est.upper()
            if est_norm and est_up != est_norm:
                continue

            items: List[dict] = []
            for anio in sorted(os.listdir(ruta_est)):
                ruta_anio = os.path.join(ruta_est, anio)
                if not os.path.isdir(ruta_anio) or not RE_ANIO.match(anio):
                    continue
                if anio_norm and anio != anio_norm:
                    continue

                for entrada in sorted(os.listdir(ruta_anio)):
                    ruta_ent = os.path.join(ruta_anio, entrada)
                    # Caso 1: subcarpeta mensual <AÑO-MES> con .jpg sueltos
                    if os.path.isdir(ruta_ent) and entrada.lower() not in CARPETAS_EXCLUIDAS:
                        dir_tmp = os.path.join(ruta_ent, "tmp")
                        for fn in sorted(os.listdir(ruta_ent)):
                            if os.path.splitext(fn)[1].lower() in EXTENSIONES_IMG:
                                ts, y_fn = _extraer_timestamp(fn)
                                items.append(
                                    {
                                        "tipo": "file",
                                        "ruta": os.path.join(ruta_ent, fn),
                                        "miembro": "",
                                        "archivo": fn,
                                        "timestamp": ts,
                                        "anio": y_fn or anio,
                                        "dir_tmp": dir_tmp,
                                    }
                                )
                    # Caso 2: archivo mensual <AÑO-MES>.zip
                    elif os.path.isfile(ruta_ent) and entrada.lower().endswith(".zip"):
                        nombre_base_zip = os.path.splitext(entrada)[0]
                        dir_tmp = os.path.join(ruta_anio, f"{nombre_base_zip}_tmp")
                        try:
                            with zipfile.ZipFile(ruta_ent, "r") as zf:
                                for info in sorted(zf.infolist(), key=lambda x: x.filename):
                                    if info.is_dir():
                                        continue
                                    fn = os.path.basename(info.filename)
                                    if os.path.splitext(fn)[1].lower() in EXTENSIONES_IMG:
                                        ts, y_fn = _extraer_timestamp(fn)
                                        items.append(
                                            {
                                                "tipo": "zip",
                                                "ruta": ruta_ent,
                                                "miembro": info.filename,
                                                "archivo": fn,
                                                "timestamp": ts,
                                                "anio": y_fn or anio,
                                                "dir_tmp": dir_tmp,
                                            }
                                        )
                        except zipfile.BadZipFile:
                            print(f"  [AVISO] ZIP corrupto omitido: {ruta_ent}")

            if items:
                items.sort(key=lambda x: (x["timestamp"], x["archivo"]))
                estaciones[(lado.upper(), est_up)] = items

    return estaciones


def _procesar_item_worker(args: Tuple[dict, str]) -> dict:
    """Worker ejecutado en proceso separado para detectar 1 foto (disco o ZIP)."""
    item, modo_diag = args
    img_bgr = None

    if item["tipo"] == "file":
        img_bgr = _leer_imagen_unicode(item["ruta"])
        res = analizar_imagen_array(img_bgr, ruta_virtual=item["ruta"])
    else:
        try:
            with zipfile.ZipFile(item["ruta"], "r") as zf:
                datos = zf.read(item["miembro"])
            arr = np.frombuffer(datos, dtype=np.uint8)
            img_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR) if arr.size > 0 else None
            res = analizar_imagen_bytes(datos, ruta_virtual=f"{item['ruta']}::{item['miembro']}")
        except Exception:
            res = analizar_imagen_array(None, ruta_virtual=item["ruta"])

    # Guardar panel de diagnóstico en tmp/ si corresponde en Pasada 1
    debe_guardar = (
        modo_diag == "todas"
        or (modo_diag == "anomalias" and (res.estado != "OK" or res.modo != "AMBOS"))
    )
    if debe_guardar:
        panel = generar_panel_diagnostico(res, img_bgr=img_bgr)
        nombre_diag = f"{os.path.splitext(item['archivo'])[0]}_diag.jpg"
        guardar_imagen_unicode(os.path.join(item["dir_tmp"], nombre_diag), panel, calidad_jpg=82)

    return {
        "timestamp": item["timestamp"],
        "archivo": item["archivo"],
        "anio": item["anio"],
        "estado": res.estado,
        "modo": res.modo,
        "x_izq": _fmt_float(res.x_izq, 2),
        "x_der": _fmt_float(res.x_der, 2),
        "x_centro_px": _fmt_float(res.x_centro, 2),
        "ancho_px": _fmt_float(res.ancho_px, 2),
        "pendiente_px_100": _fmt_float(res.pendiente_px_100, 2),
        "sigma_borde_px": _fmt_float(res.sigma_borde_px, 2),
        "filas_validas_pct": _fmt_float(res.filas_validas_pct, 1),
        "contraste_rel": _fmt_float(res.contraste_rel, 3),
        "motivo_rechazo": res.motivo_rechazo,
        "w0_tramo_px": "",
        "alerta_ancho": "0",
        "x_unificado_px": "",
        "posicion_mm": "",
        "desplazamiento_mm": "",
    }


def _cargar_csv_existente(ruta_csv: str) -> Dict[str, dict]:
    """Carga un CSV previo para ejecución incremental (key = nombre de archivo)."""
    prev: Dict[str, dict] = {}
    if not os.path.isfile(ruta_csv):
        return prev
    try:
        with open(ruta_csv, "r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                fn = row.get("archivo", "")
                if fn:
                    prev[fn] = row
    except Exception:
        pass
    return prev


def _cargar_calibracion(ruta_json: str) -> dict:
    if os.path.isfile(ruta_json):
        try:
            with open(ruta_json, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _guardar_calibracion(ruta_json: str, cal: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(ruta_json)), exist_ok=True)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump(cal, f, indent=2, ensure_ascii=False, sort_keys=True)


def calibrar_serie_temporal(
    filas: List[dict],
    w0_fijo: Optional[float] = None,
    tol_ancho_px: float = 18.0,
    ventana_w0: int = 61,
    w_min_fisico: float = 190.0,
    w_max_fisico: float = 265.0,
) -> Tuple[List[dict], Optional[float], List[int]]:
    """
    Pasada 2 sobre la serie ordenada cronológicamente de una estación (Capa 1):
      - Estima W0 por tramo estable (mediana móvil de fotos AMBOS limpias dentro de la
        banda física [w_min_fisico, w_max_fisico] o w0_fijo), evitando que episodios
        prolongados de desenfoque o sombra cilíndrica arrastren W0.
      - Detecta alertas de ancho (|W - W0| > tol_ancho_px) y rescata x_unificado_px
        comparando contra las fotos AMBOS sanas más cercanas (antes y después del
        episodio, incluso si la degradación dura varios días).
      - Proyecta unibordes (SOLO_IZQ / SOLO_DER) con W0/2.
      - Convierte a posicion_mm (origen x=0) y desplazamiento_mm (referido a x_base_px
        para eliminar el efecto brazo de palanca ante pequeñas variaciones de W0).

    Retorna (filas_calibradas, w0_mediana_global, indices_nuevas_alertas_ancho).
    """
    n = len(filas)
    if n == 0:
        return filas, w0_fijo, []

    # 1. Identificar fotos AMBOS limpias dentro de la banda física de ancho
    idx_ambos_limpios = []
    anchos_limpios = []
    idx_ambos_fallback = []
    anchos_fallback = []
    for i, r in enumerate(filas):
        if r["estado"] == "OK" and r["modo"] == "AMBOS":
            w = _parsear_float(r["ancho_px"])
            sig = _parsear_float(r["sigma_borde_px"])
            if w is not None and (sig is None or sig <= 2.5):
                idx_ambos_fallback.append(i)
                anchos_fallback.append(w)
                if w_min_fisico <= w <= w_max_fisico:
                    idx_ambos_limpios.append(i)
                    anchos_limpios.append(w)

    # Fallback defensivo si ninguna foto cae en la banda física nominal
    if not idx_ambos_limpios and idx_ambos_fallback:
        idx_ambos_limpios = idx_ambos_fallback
        anchos_limpios = anchos_fallback

    w0_global: Optional[float] = w0_fijo
    if w0_global is None and anchos_limpios:
        w0_global = float(np.median(anchos_limpios))

    # Construir arreglo de W0 por índice (mediana móvil centrada en fotos AMBOS limpias)
    w0_por_fila: List[Optional[float]] = [w0_fijo] * n
    if w0_fijo is None and idx_ambos_limpios:
        idx_arr = np.asarray(idx_ambos_limpios, dtype=np.int64)
        w_arr = np.asarray(anchos_limpios, dtype=np.float64)
        mitad = max(2, ventana_w0 // 2)
        for i in range(n):
            pos = int(np.searchsorted(idx_arr, i))
            k0 = max(0, pos - mitad)
            k1 = min(len(w_arr), pos + mitad + 1)
            if k1 > k0:
                w0_por_fila[i] = float(np.median(w_arr[k0:k1]))
            else:
                w0_por_fila[i] = w0_global

    # Arreglos auxiliares de bordes válidos y fotos AMBOS sanas (sin alerta de ancho)
    xl_vals = [_parsear_float(r["x_izq"]) for r in filas]
    xr_vals = [_parsear_float(r["x_der"]) for r in filas]

    idx_sanos_list: List[int] = []
    xl_sanos_list: List[float] = []
    xr_sanos_list: List[float] = []
    for i, r in enumerate(filas):
        if r["estado"] == "OK" and r["modo"] == "AMBOS":
            w = _parsear_float(r["ancho_px"])
            w0 = w0_por_fila[i]
            if (
                w is not None
                and w0 is not None
                and abs(w - w0) <= tol_ancho_px
                and xl_vals[i] is not None
                and xr_vals[i] is not None
            ):
                idx_sanos_list.append(i)
                xl_sanos_list.append(xl_vals[i])
                xr_sanos_list.append(xr_vals[i])

    idx_sanos_arr = np.asarray(idx_sanos_list, dtype=np.int64)
    xl_sanos_arr = np.asarray(xl_sanos_list, dtype=np.float64)
    xr_sanos_arr = np.asarray(xr_sanos_list, dtype=np.float64)

    def _mediana_vecina_sana(i_ref: int, k_lado: int = 5) -> Tuple[Optional[float], Optional[float]]:
        """Mediana de x_izq y x_der en las fotos AMBOS sanas más cercanas antes y después."""
        if idx_sanos_arr.size == 0:
            return None, None
        pos = int(np.searchsorted(idx_sanos_arr, i_ref))
        k0 = max(0, pos - k_lado)
        k1 = min(idx_sanos_arr.size, pos + k_lado)
        if k1 <= k0:
            return None, None
        return float(np.median(xl_sanos_arr[k0:k1])), float(np.median(xr_sanos_arr[k0:k1]))

    indices_alerta_ancho: List[int] = []
    x_base_px: Optional[float] = None

    for i, r in enumerate(filas):
        w0 = w0_por_fila[i]
        r["w0_tramo_px"] = _fmt_float(w0, 2)
        r["alerta_ancho"] = "0"
        r["x_unificado_px"] = ""
        r["posicion_mm"] = ""
        r["desplazamiento_mm"] = ""

        if r["estado"] != "OK":
            continue

        xl = xl_vals[i]
        xr = xr_vals[i]
        xc = _parsear_float(r["x_centro_px"])
        w = _parsear_float(r["ancho_px"])

        x_unif: Optional[float] = None

        if r["modo"] == "AMBOS":
            if w0 is not None and w is not None and abs(w - w0) > tol_ancho_px:
                # Mecanismo 2: alerta de ancho -> elegir borde coherente con tramos sanos
                r["alerta_ancho"] = "1"
                indices_alerta_ancho.append(i)
                med_l, med_r = _mediana_vecina_sana(i)
                err_l = abs(xl - med_l) if (xl is not None and med_l is not None) else float("inf")
                err_r = abs(xr - med_r) if (xr is not None and med_r is not None) else float("inf")
                if err_r <= err_l and xr is not None:
                    x_unif = xr - 0.5 * w0
                elif xl is not None:
                    x_unif = xl + 0.5 * w0
                else:
                    x_unif = xc
            else:
                x_unif = xc
        elif r["modo"] == "SOLO_IZQ":
            x_unif = (xl + 0.5 * w0) if (xl is not None and w0 is not None) else None
        elif r["modo"] == "SOLO_DER":
            x_unif = (xr - 0.5 * w0) if (xr is not None and w0 is not None) else None

        if x_unif is not None:
            r["x_unificado_px"] = _fmt_float(x_unif, 2)
            if w0 is not None and w0 > 0:
                escala = DIAMETRO_CABLE_MM / w0
                pos_mm = x_unif * escala
                if x_base_px is None:
                    x_base_px = x_unif
                desp_mm = (x_unif - x_base_px) * escala
                r["posicion_mm"] = _fmt_float(pos_mm, 4)
                r["desplazamiento_mm"] = _fmt_float(desp_mm, 4)

    return filas, w0_global, indices_alerta_ancho


def _escribir_csv(ruta: str, filas: List[dict], recalcular_desplazamiento_local: bool = False) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    filas_out = filas
    if recalcular_desplazamiento_local:
        filas_out = []
        x_base_local: Optional[float] = None
        base_mm: Optional[float] = None
        for r in filas:
            rc = dict(r)
            xu = _parsear_float(rc.get("x_unificado_px", ""))
            w0 = _parsear_float(rc.get("w0_tramo_px", ""))
            pm = _parsear_float(rc.get("posicion_mm", ""))
            if xu is not None and w0 is not None and w0 > 0:
                if x_base_local is None:
                    x_base_local = xu
                rc["desplazamiento_mm"] = _fmt_float((xu - x_base_local) * (DIAMETRO_CABLE_MM / w0), 4)
            elif pm is not None:
                if base_mm is None:
                    base_mm = pm
                rc["desplazamiento_mm"] = _fmt_float(pm - base_mm, 4)
            filas_out.append(rc)

    with open(ruta, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CAMPOS_CSV, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(filas_out)


def _generar_diag_alertas_ancho(items_por_archivo: Dict[str, dict], filas: List[dict], indices: List[int]) -> int:
    """Genera paneles JPEG en tmp/ para fotos AMBOS que dispararon alerta_ancho en Pasada 2."""
    generados = 0
    for idx in indices:
        r = filas[idx]
        item = items_por_archivo.get(r["archivo"])
        if not item:
            continue
        nombre_diag = f"{os.path.splitext(item['archivo'])[0]}_diag.jpg"
        ruta_diag = os.path.join(item["dir_tmp"], nombre_diag)
        if os.path.isfile(ruta_diag):
            continue
        img_bgr = None
        if item["tipo"] == "file":
            img_bgr = _leer_imagen_unicode(item["ruta"])
            res = analizar_imagen_array(img_bgr, ruta_virtual=item["ruta"])
        else:
            try:
                with zipfile.ZipFile(item["ruta"], "r") as zf:
                    datos = zf.read(item["miembro"])
                arr = np.frombuffer(datos, dtype=np.uint8)
                img_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR) if arr.size > 0 else None
                res = analizar_imagen_bytes(datos, ruta_virtual=item["ruta"])
            except Exception:
                continue
        panel = generar_panel_diagnostico(res, img_bgr=img_bgr, alerta_extra="ALERTA | ANCHO")
        if guardar_imagen_unicode(ruta_diag, panel, calidad_jpg=82):
            generados += 1
    return generados


def ejecutar_fusion_preprocesadas(
    dir_preproc: str,
    salida: str,
    tol_ancho: float = 18.0,
) -> int:
    """
    Fusiona mediciones OK obtenidas desde imágenes preprocesadas en los CSV
    existentes de <salida>, sin modificar jamás las fotografías originales.
    """
    if not os.path.isdir(dir_preproc):
        print(f"[ERROR] No existe la carpeta de preprocesadas: {dir_preproc}")
        return 1

    # Agrupar imágenes preprocesadas por (lado, estacion)
    por_estacion: Dict[Tuple[str, str], List[str]] = {}
    for root, dirs, files in os.walk(dir_preproc):
        dirs[:] = sorted(dirs)
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() not in EXTENSIONES_IMG:
                continue
            m = RE_ESTANDAR.match(fn)
            if not m:
                continue
            est = m.group("est").upper()
            lado = est[:3]
            por_estacion.setdefault((lado, est), []).append(os.path.join(root, fn))

    if not por_estacion:
        print(f"[AVISO] No se encontraron fotografías estándar en: {dir_preproc}")
        return 0

    ruta_cal = os.path.join(salida, "calibracion_estaciones.json")
    calibracion = _cargar_calibracion(ruta_cal)
    ruta_resumen = os.path.join(salida, "resumen_estaciones.csv")
    resumen_map: Dict[str, dict] = {}
    if os.path.isfile(ruta_resumen):
        with open(ruta_resumen, "r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                resumen_map[r["estacion"]] = r

    print("============================================================")
    print("  FUSIÓN DE MEDICIONES PREPROCESADAS EN CSV (RSA)")
    print("============================================================")
    print(f"Preprocesadas : {dir_preproc}")
    print(f"Resultados    : {salida}\n")

    for (lado, est), rutas in sorted(por_estacion.items()):
        dir_est_out = os.path.join(salida, lado, est)
        ruta_serie = os.path.join(dir_est_out, f"{est}_serie_completa.csv")
        mapa_prev = _cargar_csv_existente(ruta_serie)
        if not mapa_prev:
            print(f"  [AVISO] No existe CSV previo para {est} ({ruta_serie}); omitida.")
            continue

        rescatadas = 0
        siguen_inv = 0
        for fp in rutas:
            fn = os.path.basename(fp)
            ts, anio = _extraer_timestamp(fn)
            img_bgr = _leer_imagen_unicode(fp)
            res = analizar_imagen_array(img_bgr, ruta_virtual=fp)
            if res.estado != "OK":
                siguen_inv += 1
                continue

            mapa_prev[fn] = {
                "timestamp": ts,
                "archivo": fn,
                "anio": anio,
                "estado": res.estado,
                "modo": res.modo,
                "x_izq": _fmt_float(res.x_izq, 2),
                "x_der": _fmt_float(res.x_der, 2),
                "x_centro_px": _fmt_float(res.x_centro, 2),
                "ancho_px": _fmt_float(res.ancho_px, 2),
                "pendiente_px_100": _fmt_float(res.pendiente_px_100, 2),
                "sigma_borde_px": _fmt_float(res.sigma_borde_px, 2),
                "filas_validas_pct": _fmt_float(res.filas_validas_pct, 1),
                "contraste_rel": _fmt_float(res.contraste_rel, 3),
                "motivo_rechazo": "rescatada_preproc",
                "w0_tramo_px": "",
                "alerta_ancho": "0",
                "x_unificado_px": "",
                "posicion_mm": "",
                "desplazamiento_mm": "",
            }
            rescatadas += 1

        filas_est = sorted(mapa_prev.values(), key=lambda r: (r.get("timestamp", ""), r.get("archivo", "")))
        w0_fijo = None
        if est in calibracion and isinstance(calibracion[est], dict):
            w0_fijo = calibracion[est].get("w0_fijo_px")

        filas_est, w0_med, _ = calibrar_serie_temporal(filas_est, w0_fijo=w0_fijo, tol_ancho_px=tol_ancho)

        # Guardar serie completa y CSVs anuales actualizados
        _escribir_csv(ruta_serie, filas_est, recalcular_desplazamiento_local=False)
        por_anio: Dict[str, List[dict]] = {}
        for r in filas_est:
            y = r.get("anio") or (r.get("timestamp", "")[:4]) or "SIN_ANIO"
            por_anio.setdefault(y, []).append(r)
        for y, filas_y in sorted(por_anio.items()):
            _escribir_csv(os.path.join(dir_est_out, f"{est}_{y}.csv"), filas_y, recalcular_desplazamiento_local=True)

        n_tot = len(filas_est)
        n_amb = sum(1 for r in filas_est if r["estado"] == "OK" and r["modo"] == "AMBOS")
        n_uni = sum(1 for r in filas_est if r["estado"] == "OK" and r["modo"] in {"SOLO_IZQ", "SOLO_DER"})
        n_ale = sum(1 for r in filas_est if r.get("alerta_ancho") == "1")
        n_inv = sum(1 for r in filas_est if r["estado"] != "OK")
        pct_ok = 100.0 * (n_amb + n_uni) / max(n_tot, 1)

        resumen_map[est] = {
            "lado": lado,
            "estacion": est,
            "total_fotos": n_tot,
            "ok_ambos": n_amb,
            "ok_uniborde": n_uni,
            "alerta_ancho": n_ale,
            "invalidas": n_inv,
            "pct_validas": f"{pct_ok:.1f}",
            "w0_mediana_px": _fmt_float(w0_med, 2),
        }

        print(
            f"  [OK] {est}: +{rescatadas} rescatadas (siguen inv={siguen_inv}) -> "
            f"AMBOS={n_amb} | UNIBORDE={n_uni} | ALERTA_W={n_ale} | INVALIDAS={n_inv} ({pct_ok:.1f}% válidas)"
        )

    # Actualizar resumen_estaciones.csv manteniendo todas las estaciones ordenadas
    if resumen_map:
        campos_res = [
            "lado",
            "estacion",
            "total_fotos",
            "ok_ambos",
            "ok_uniborde",
            "alerta_ancho",
            "invalidas",
            "pct_validas",
            "w0_mediana_px",
        ]
        filas_res = sorted(resumen_map.values(), key=lambda r: (r["lado"], r["estacion"]))
        with open(ruta_resumen, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=campos_res)
            w.writeheader()
            w.writerows(filas_res)
        print(f"\n[OK] Resumen actualizado: {ruta_resumen}")

    print("============================================================")
    return 0


def ejecutar_recalibracion_csv(
    salida: str,
    filtro_estacion: Optional[str] = None,
    tol_ancho: float = 18.0,
) -> int:
    """
    Modo rápido (--recalibrar-csv): re-ejecuta únicamente la Pasada 2
    (calibrar_serie_temporal) sobre los *_serie_completa.csv existentes en `salida`,
    sin releer las fotografías ni los ZIPs originales.
    """
    if not os.path.isdir(salida):
        print(f"[ERROR] No existe la carpeta de resultados: {salida}")
        return 1

    print("============================================================")
    print("  RECALIBRACIÓN RÁPIDA DE SERIES TEMPORALES (PASADA 2)")
    print("============================================================")
    print(f"Carpeta CSV : {salida}")
    if filtro_estacion:
        print(f"Estación    : {filtro_estacion.upper()}")
    print()

    ruta_cal = os.path.join(salida, "calibracion_estaciones.json")
    calibracion = _cargar_calibracion(ruta_cal)

    ruta_resumen = os.path.join(salida, "resumen_estaciones.csv")
    resumen_map: Dict[str, dict] = {}
    if os.path.isfile(ruta_resumen):
        try:
            with open(ruta_resumen, "r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    if row.get("estacion"):
                        resumen_map[row["estacion"]] = row
        except Exception:
            pass

    t_ini = time.perf_counter()
    encontradas = 0

    for lado in ("DER", "IZQ"):
        dir_lado = os.path.join(salida, lado)
        if not os.path.isdir(dir_lado):
            continue
        for est in sorted(os.listdir(dir_lado)):
            if filtro_estacion and est.upper() != filtro_estacion.upper():
                continue
            dir_est = os.path.join(dir_lado, est)
            ruta_serie = os.path.join(dir_est, f"{est}_serie_completa.csv")
            if not os.path.isfile(ruta_serie):
                continue

            encontradas += 1
            prev_map = _cargar_csv_existente(ruta_serie)
            filas_est = sorted(prev_map.values(), key=lambda r: (r.get("timestamp", ""), r.get("archivo", "")))

            w0_fijo = None
            if est in calibracion and isinstance(calibracion[est], dict):
                w0_fijo = calibracion[est].get("w0_fijo_px")

            filas_est, w0_med, _ = calibrar_serie_temporal(
                filas_est,
                w0_fijo=w0_fijo,
                tol_ancho_px=tol_ancho,
            )

            cal_entry = calibracion.get(est, {}) if isinstance(calibracion.get(est), dict) else {}
            cal_entry["w0_autodetectado_px"] = round(w0_med, 2) if w0_med is not None else None
            cal_entry.setdefault("w0_fijo_px", None)
            calibracion[est] = cal_entry

            _escribir_csv(ruta_serie, filas_est, recalcular_desplazamiento_local=False)

            por_anio: Dict[str, List[dict]] = {}
            for r in filas_est:
                y = r.get("anio") or (r.get("timestamp", "")[:4]) or "SIN_ANIO"
                por_anio.setdefault(y, []).append(r)
            for y, filas_y in sorted(por_anio.items()):
                _escribir_csv(os.path.join(dir_est, f"{est}_{y}.csv"), filas_y, recalcular_desplazamiento_local=True)

            n_tot = len(filas_est)
            n_amb = sum(1 for r in filas_est if r["estado"] == "OK" and r["modo"] == "AMBOS")
            n_uni = sum(1 for r in filas_est if r["estado"] == "OK" and r["modo"] in {"SOLO_IZQ", "SOLO_DER"})
            n_ale = sum(1 for r in filas_est if r.get("alerta_ancho") == "1")
            n_inv = sum(1 for r in filas_est if r["estado"] != "OK")
            pct_ok = 100.0 * (n_amb + n_uni) / max(n_tot, 1)

            resumen_map[est] = {
                "lado": lado,
                "estacion": est,
                "total_fotos": n_tot,
                "ok_ambos": n_amb,
                "ok_uniborde": n_uni,
                "alerta_ancho": n_ale,
                "invalidas": n_inv,
                "pct_validas": f"{pct_ok:.1f}",
                "w0_mediana_px": _fmt_float(w0_med, 2),
            }
            print(
                f"  [OK] {est:<9}: AMBOS={n_amb:>5} | UNIBORDE={n_uni:>4} | "
                f"ALERTA_W={n_ale:>4} | INVALIDAS={n_inv:>4} ({pct_ok:5.1f}%) | W0={_fmt_float(w0_med, 2)} px"
            )

    if encontradas == 0:
        print("[AVISO] No se encontraron archivos *_serie_completa.csv para recalibrar.")
        return 0

    _guardar_calibracion(ruta_cal, calibracion)
    if resumen_map:
        campos_res = [
            "lado",
            "estacion",
            "total_fotos",
            "ok_ambos",
            "ok_uniborde",
            "alerta_ancho",
            "invalidas",
            "pct_validas",
            "w0_mediana_px",
        ]
        filas_res = sorted(resumen_map.values(), key=lambda r: (r["lado"], r["estacion"]))
        with open(ruta_resumen, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=campos_res)
            w.writeheader()
            w.writerows(filas_res)

    dt = time.perf_counter() - t_ini
    print(f"\n[OK] Recalibración completada ({encontradas} estaciones) en {dt:.2f} s.")
    print("============================================================")
    return 0


def asistente_interactivo() -> argparse.Namespace:
    print("============================================================")
    print("  ANALIZADOR POR LOTES DE COORDINÓMETROS (DETECTOR 1D)")
    print("============================================================\n")

    origen = input(f"Carpeta raíz de fotos [{ORIGEN_DEFECTO}]: ").strip().strip('"')
    if not origen:
        origen = ORIGEN_DEFECTO

    salida_def = (
        SALIDA_DEFECTO
        if os.path.normcase(os.path.normpath(origen)) == os.path.normcase(os.path.normpath(ORIGEN_DEFECTO))
        else os.path.join(os.path.dirname(os.path.normpath(origen)), "Resultados")
    )
    salida = input(f"Carpeta de salida para CSV [{salida_def}]: ").strip().strip('"')
    if not salida:
        salida = salida_def

    estacion = input("Estación específica (ej. IZQ-N1-X) [Enter = TODAS]: ").strip().upper() or None
    anio = input("Año específico (ej. 2022) [Enter = TODOS]: ").strip() or None

    print("\n¿Guardar imágenes de diagnóstico con bordes en carpetas tmp/?")
    print("  1. Ninguna (máxima velocidad, solo CSV)")
    print("  2. Solo anomalías y unibordes [Recomendado]")
    print("  3. Todas las fotos procesadas")
    op_diag = input("Seleccione opción [2]: ").strip() or "2"
    mapa_diag = {"1": "ninguna", "2": "anomalias", "3": "todas"}
    guardar_diag = mapa_diag.get(op_diag, "anomalias")

    forzar_in = input("\n¿Reprocesar fotos ya existentes en CSV? (s/N) [N]: ").strip().lower()
    forzar = forzar_in in {"s", "si", "sí", "y", "yes"}

    return argparse.Namespace(
        origen=origen,
        salida=salida,
        estacion=estacion,
        anio=anio,
        guardar_diag=guardar_diag,
        forzar=forzar,
        workers=min(os.cpu_count() or 4, 8),
        tol_ancho=18.0,
    )


def main() -> int:
    if len(sys.argv) == 1:
        args = asistente_interactivo()
    else:
        parser = argparse.ArgumentParser(
            description="Analizador por lotes de series temporales de coordinómetros (Detector 1D)."
        )
        parser.add_argument("--origen", default=ORIGEN_DEFECTO, help="Carpeta raíz con <LADO>/<ESTACION>/<AÑO>/...")
        parser.add_argument(
            "--salida",
            default=None,
            help=f"Carpeta de salida para CSV (defecto: {SALIDA_DEFECTO} o <padre_origen>/Resultados).",
        )
        parser.add_argument("--estacion", default=None, help="Filtrar una estación (ej. IZQ-N1-X).")
        parser.add_argument("--anio", default=None, help="Filtrar un año (ej. 2022).")
        parser.add_argument(
            "--guardar-diag",
            choices=["ninguna", "anomalias", "todas"],
            default="anomalias",
            help="Qué paneles de diagnóstico guardar en carpetas tmp/ (defecto: anomalias).",
        )
        parser.add_argument("--forzar", action="store_true", help="Reprocesar todas las fotos ignorando CSV previos.")
        parser.add_argument(
            "--workers",
            type=int,
            default=min(os.cpu_count() or 4, 8),
            help="Número de procesos en paralelo.",
        )
        parser.add_argument(
            "--tol-ancho",
            type=float,
            default=18.0,
            help="Tolerancia en px respecto a W0 para disparar alerta de ancho (defecto: 18.0).",
        )
        parser.add_argument(
            "--fusionar-preprocesadas",
            default=None,
            help="Carpeta con fotos preprocesadas para fusionar rescates OK en los CSV existentes sin tocar originales.",
        )
        parser.add_argument(
            "--recalibrar-csv",
            action="store_true",
            help="Recalibrar únicamente la Pasada 2 (W0, alertas de ancho y mm) sobre los CSV existentes sin releer fotos.",
        )
        args = parser.parse_args()
        if not args.salida:
            if os.path.normcase(os.path.normpath(args.origen)) == os.path.normcase(os.path.normpath(ORIGEN_DEFECTO)):
                args.salida = SALIDA_DEFECTO
            else:
                args.salida = os.path.join(os.path.dirname(os.path.normpath(args.origen)), "Resultados")

    if getattr(args, "fusionar_preprocesadas", None):
        return ejecutar_fusion_preprocesadas(
            dir_preproc=os.path.abspath(args.fusionar_preprocesadas),
            salida=os.path.abspath(args.salida),
            tol_ancho=args.tol_ancho,
        )

    if getattr(args, "recalibrar_csv", False):
        return ejecutar_recalibracion_csv(
            salida=os.path.abspath(args.salida),
            filtro_estacion=args.estacion,
            tol_ancho=args.tol_ancho,
        )

    origen = os.path.abspath(args.origen)
    salida = os.path.abspath(args.salida)

    if not os.path.isdir(origen):
        print(f"[ERROR] No existe la carpeta de origen: {origen}")
        return 1

    print("\nEscaneando estructura de estaciones...")
    estaciones = descubrir_estaciones(origen, filtro_estacion=args.estacion, filtro_anio=args.anio)
    if not estaciones:
        print("[AVISO] No se encontraron fotografías que coincidan con los filtros indicados.")
        return 0

    total_fotos_global = sum(len(v) for v in estaciones.values())
    print(f"Estaciones encontradas: {len(estaciones)} | Fotografías totales: {total_fotos_global}")
    print(f"Salida CSV            : {salida}")
    print(f"Diagnóstico en tmp/   : {args.guardar_diag} | Procesos: {args.workers} | Incremental: {not args.forzar}\n")

    ruta_cal = os.path.join(salida, "calibracion_estaciones.json")
    calibracion = _cargar_calibracion(ruta_cal)
    resumen_global: List[dict] = []
    t_inicio = time.perf_counter()

    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for (lado, est), items in estaciones.items():
            t_est = time.perf_counter()
            dir_est_out = os.path.join(salida, lado, est)
            ruta_serie = os.path.join(dir_est_out, f"{est}_serie_completa.csv")

            prev_map = {} if args.forzar else _cargar_csv_existente(ruta_serie)
            nuevos = [it for it in items if it["archivo"] not in prev_map]
            reutilizados = len(items) - len(nuevos)

            print(f"[{est}] Total: {len(items)} fotos ({len(nuevos)} nuevas, {reutilizados} en caché)...")

            filas_nuevas: List[dict] = []
            if nuevos:
                tareas = [(it, args.guardar_diag) for it in nuevos]
                for k, fila in enumerate(pool.map(_procesar_item_worker, tareas, chunksize=16), start=1):
                    filas_nuevas.append(fila)
                    if k % 250 == 0 or k == len(nuevos):
                        print(f"  -> {k}/{len(nuevos)} procesadas...", end="\r", flush=True)
                print()

            # Combinar filas previas (solo las presentes o todas las del histórico) + nuevas
            mapa_final: Dict[str, dict] = dict(prev_map)
            for fn_row in filas_nuevas:
                mapa_final[fn_row["archivo"]] = fn_row

            # Si se filtró por año, conservar el orden cronológico de los items seleccionados
            if args.anio:
                filas_est = [mapa_final[it["archivo"]] for it in items if it["archivo"] in mapa_final]
            else:
                filas_est = sorted(mapa_final.values(), key=lambda r: (r.get("timestamp", ""), r.get("archivo", "")))

            # Pasada 2: calibración W0 + alertas de ancho + proyección uniborde + mm
            w0_fijo = None
            if est in calibracion and isinstance(calibracion[est], dict):
                w0_fijo = calibracion[est].get("w0_fijo_px")

            filas_est, w0_med, idx_alertas = calibrar_serie_temporal(
                filas_est,
                w0_fijo=w0_fijo,
                tol_ancho_px=args.tol_ancho,
            )

            # Si modo_diag == 'anomalias', generar paneles faltantes para alertas de ancho
            if args.guardar_diag == "anomalias" and idx_alertas:
                items_map = {it["archivo"]: it for it in items}
                _generar_diag_alertas_ancho(items_map, filas_est, idx_alertas)

            # Actualizar calibración registrada
            cal_entry = calibracion.get(est, {}) if isinstance(calibracion.get(est), dict) else {}
            cal_entry["w0_autodetectado_px"] = round(w0_med, 2) if w0_med is not None else None
            cal_entry.setdefault("w0_fijo_px", None)
            calibracion[est] = cal_entry

            # Guardar CSV consolidado (si no se filtró por año) y CSV por año
            if not args.anio:
                _escribir_csv(ruta_serie, filas_est, recalcular_desplazamiento_local=False)

            por_anio: Dict[str, List[dict]] = {}
            for r in filas_est:
                y = r.get("anio") or (r.get("timestamp", "")[:4]) or "SIN_ANIO"
                por_anio.setdefault(y, []).append(r)

            for y, filas_y in sorted(por_anio.items()):
                ruta_y = os.path.join(dir_est_out, f"{est}_{y}.csv")
                _escribir_csv(ruta_y, filas_y, recalcular_desplazamiento_local=True)

            n_tot = len(filas_est)
            n_amb = sum(1 for r in filas_est if r["estado"] == "OK" and r["modo"] == "AMBOS")
            n_uni = sum(1 for r in filas_est if r["estado"] == "OK" and r["modo"] in {"SOLO_IZQ", "SOLO_DER"})
            n_ale = sum(1 for r in filas_est if r.get("alerta_ancho") == "1")
            n_inv = sum(1 for r in filas_est if r["estado"] != "OK")
            pct_ok = 100.0 * (n_amb + n_uni) / max(n_tot, 1)
            dt_est = time.perf_counter() - t_est

            print(
                f"  [OK] {est}: AMBOS={n_amb} | UNIBORDE={n_uni} | ALERTA_W={n_ale} | "
                f"INVALIDAS={n_inv} ({pct_ok:.1f}% válidas) | W0={_fmt_float(w0_med, 1) or '-'} px | {dt_est:.1f}s\n"
            )

            resumen_global.append(
                {
                    "lado": lado,
                    "estacion": est,
                    "total_fotos": n_tot,
                    "ok_ambos": n_amb,
                    "ok_uniborde": n_uni,
                    "alerta_ancho": n_ale,
                    "invalidas": n_inv,
                    "pct_validas": f"{pct_ok:.1f}",
                    "w0_mediana_px": _fmt_float(w0_med, 2),
                }
            )

    _guardar_calibracion(ruta_cal, calibracion)

    ruta_resumen = os.path.join(salida, "resumen_estaciones.csv")
    os.makedirs(salida, exist_ok=True)
    with open(ruta_resumen, "w", encoding="utf-8", newline="") as f:
        campos_res = [
            "lado",
            "estacion",
            "total_fotos",
            "ok_ambos",
            "ok_uniborde",
            "alerta_ancho",
            "invalidas",
            "pct_validas",
            "w0_mediana_px",
        ]
        writer = csv.DictWriter(f, fieldnames=campos_res)
        writer.writeheader()
        writer.writerows(resumen_global)

    dt_total = time.perf_counter() - t_inicio
    print("============================================================")
    print(f"  ANÁLISIS COMPLETADO en {dt_total:.1f} s")
    print(f"  Resumen     : {ruta_resumen}")
    print(f"  Calibración : {ruta_cal}")
    print("============================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
