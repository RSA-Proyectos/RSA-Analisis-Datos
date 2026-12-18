#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Detector 1D robusto de posición de cable para coordinómetros ópticos (RSA).

Diseñado para imágenes de péndulos invertidos (600x300 px) con patologías reales
de galería:
  - Bandas horizontales negras por rolling shutter + PWM del LED.
  - Subexposición severa y viñeteo de iluminación.
  - Protuberancias de óxido/partículas en los bordes y ligera inclinación del cable.
  - Reflejos metálicos internos y sombras laterales de chasis.
  - Encuadres uniborde (SOLO_IZQ / SOLO_DER).
  - Descarte automático de fotos vacías, negras, quemadas o empañadas por condensación.

Dependencias: únicamente numpy y opencv (cv2), compatible tanto con Windows 11
como con Raspberry Pi.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import os
import cv2
import numpy as np


@dataclass
class ResultadoBorde:
    """Resultado del ajuste robusto de un borde vertical (izquierdo o derecho)."""
    x_en_centro: float
    pendiente: float  # dx / dy (px horizontales por px vertical)
    sigma_px: float
    n_franjas_total: int
    n_inliers: int
    puntos_y: List[float] = field(default_factory=list)
    puntos_x: List[float] = field(default_factory=list)
    es_inlier: List[bool] = field(default_factory=list)


@dataclass
class ResultadoDeteccion:
    """Resultado completo de la detección 1D sobre una fotografía."""
    ruta: str
    estado: str  # "OK" | "INVALIDA"
    modo: str  # "AMBOS" | "SOLO_IZQ" | "SOLO_DER" | "NINGUNO"
    motivo_rechazo: str = ""
    x_izq: Optional[float] = None
    x_der: Optional[float] = None
    x_centro: Optional[float] = None
    ancho_px: Optional[float] = None
    pendiente_px_100: Optional[float] = None
    sigma_borde_px: Optional[float] = None
    filas_validas_pct: float = 0.0
    contraste_rel: float = 0.0
    contraste_abs: float = 0.0
    fondo_izq_valido: bool = False
    fondo_der_valido: bool = False
    borde_izq: Optional[ResultadoBorde] = None
    borde_der: Optional[ResultadoBorde] = None
    # Datos auxiliares para visualización de diagnóstico
    mascara_filas: Optional[np.ndarray] = None
    perfil_1d: Optional[np.ndarray] = None
    gradiente_1d: Optional[np.ndarray] = None


def _leer_imagen_unicode(ruta: str) -> Optional[np.ndarray]:
    """Lee una imagen soportando rutas Unicode en Windows."""
    if not os.path.isfile(ruta) or os.path.getsize(ruta) == 0:
        return None
    try:
        datos = np.fromfile(ruta, dtype=np.uint8)
        if datos.size == 0:
            return None
        return cv2.imdecode(datos, cv2.IMREAD_COLOR)
    except Exception:
        return None


def _suavizar_gauss_1d(senal: np.ndarray, sigma: float = 2.0) -> np.ndarray:
    """Aplica suavizado Gaussiano 1D con padding por replicación."""
    radio = max(1, int(round(3.0 * sigma)))
    x = np.arange(-radio, radio + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (x / sigma) ** 2)
    kernel /= np.sum(kernel)
    padded = np.pad(senal.astype(np.float32), radio, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def _pico_subpixel(valores: np.ndarray, idx: int) -> float:
    """Refinamiento parabólico de 3 puntos alrededor de un extremo local."""
    if idx <= 0 or idx >= len(valores) - 1:
        return float(idx)
    y0 = float(valores[idx - 1])
    y1 = float(valores[idx])
    y2 = float(valores[idx + 1])
    denom = (y0 - 2.0 * y1 + y2)
    if abs(denom) < 1e-9:
        return float(idx)
    delta = 0.5 * (y0 - y2) / denom
    delta = max(-0.5, min(0.5, delta))
    return float(idx) + delta


def _detectar_borde_en_perfil(
    perfil: np.ndarray,
    lado: str,
    x_guia: Optional[float] = None,
    ventana: int = 28,
    sigma: float = 1.8,
) -> Tuple[Optional[float], float]:
    """
    Localiza un borde ('izq' = caída claro->oscuro, 'der' = subida oscuro->claro)
    en un perfil 1D normalizado.

    Retorna (x_subpixel, magnitud_gradiente).
    """
    n = len(perfil)
    suave = _suavizar_gauss_1d(perfil, sigma=sigma)
    grad = np.gradient(suave)

    if x_guia is not None:
        i0 = max(2, int(round(x_guia)) - ventana)
        i1 = min(n - 3, int(round(x_guia)) + ventana)
        if i1 <= i0:
            return None, 0.0
        sub = grad[i0 : i1 + 1]
        if lado == "izq":
            rel_idx = int(np.argmin(sub))
            mag = float(-sub[rel_idx])
        else:
            rel_idx = int(np.argmax(sub))
            mag = float(sub[rel_idx])
        idx = i0 + rel_idx
        if mag < 0.002:
            return None, mag
        x_sub = _pico_subpixel(-grad if lado == "izq" else grad, idx)
        return x_sub, mag

    return None, 0.0


def _localizar_borde_externo_global(
    perfil_suave: np.ndarray,
    grad: np.ndarray,
    lado: str,
    p_min: float,
    p_max: float,
) -> Optional[float]:
    """
    Localiza el borde más externo conectado a la meseta de fondo ('izq' o 'der').

    Evita caer en reflejos internos del cable avanzando desde el margen de fondo
    claro hacia el interior y buscando la primera caída/subida significativa que
    marca la frontera real entre el fondo plano y el cable.
    """
    n = len(perfil_suave)
    rango = max(p_max - p_min, 1e-6)

    if lado == "izq":
        # Nivel de fondo local en la meseta izquierda
        fondo_local = float(np.median(perfil_suave[: min(15, n)]))
        rango_local = max(fondo_local - p_min, 1e-6)
        umbral_salida = fondo_local - 0.06 * rango_local
        umbral_cruce = p_min + 0.50 * rango_local

        # Encontrar primer punto donde el perfil cae por debajo del umbral medio
        cruces = np.where(perfil_suave < umbral_cruce)[0]
        if len(cruces) == 0:
            return None
        x_cruce = int(cruces[0])

        # Buscar hacia atrás si hay una transición externa más suave (reflejo en borde)
        # donde el perfil ya bajó respecto a la meseta plana del fondo izquierdo
        salidas = np.where(perfil_suave[: x_cruce + 1] < umbral_salida)[0]
        x_ref = int(salidas[0]) if len(salidas) > 0 else x_cruce

        # Evaluar pico negativo de gradiente alrededor de x_ref y x_cruce
        g_neg = -grad
        # Ventana principal alrededor del cruce fuerte
        a0 = max(2, x_cruce - 25)
        a1 = min(n - 3, x_cruce + 25)
        idx_cruce = a0 + int(np.argmax(g_neg[a0 : a1 + 1]))
        mag_cruce = float(g_neg[idx_cruce])

        # Buscar joroba especular brillante previa a x_cruce (cara iluminada del cilindro
        # más brillante que el fondo retroiluminado, precedida por micro-muesca de contorno)
        j0 = max(15, x_cruce - 95)
        j1 = max(j0 + 1, x_cruce - 10)
        if j1 > j0 + 8:
            x_peak = j0 + int(np.argmax(perfil_suave[j0:j1]))
            peak_val = float(perfil_suave[x_peak])
            # Buscar la subida positiva inmediatamente a la izquierda de la joroba
            s0 = max(4, x_peak - 18)
            s1 = max(s0 + 1, x_peak)
            x_subida = s0 + int(np.argmax(grad[s0:s1]))
            mag_subida = float(grad[x_subida])
            # Nivel del fondo plano inmediatamente antes de la muesca/subida
            fp0 = max(0, x_subida - 36)
            fp1 = max(fp0 + 1, x_subida - 10)
            fondo_prev = float(np.median(perfil_suave[fp0:fp1]))
            if (
                mag_subida >= 0.010
                and (peak_val - fondo_prev) >= 0.035 * rango_local
            ):
                m0 = max(2, x_subida - 16)
                m1 = max(m0 + 1, x_subida)
                idx_muesca = m0 + int(np.argmax(g_neg[m0:m1]))
                mag_muesca = float(g_neg[idx_muesca])
                if mag_muesca >= 0.002:
                    return _pico_subpixel(g_neg, idx_muesca)

        # Si x_ref está claramente más afuera (ej. mitad izquierda del cable iluminada)
        if x_cruce - x_ref > 15:
            b0 = max(2, x_ref - 12)
            b1 = min(n - 3, x_ref + 14)
            idx_ext = b0 + int(np.argmax(g_neg[b0 : b1 + 1]))
            mag_ext = float(g_neg[idx_ext])
            # Exigir máximo local estricto separado por un valle respecto a idx_cruce
            es_pico_local = (
                b0 < idx_ext < b1
                and g_neg[idx_ext] >= g_neg[idx_ext - 1]
                and g_neg[idx_ext] >= g_neg[idx_ext + 1]
            )
            tiene_valle = (
                idx_cruce - idx_ext > 4
                and float(np.min(g_neg[idx_ext + 1 : idx_cruce])) <= 0.65 * mag_ext
            )
            if es_pico_local and tiene_valle and mag_ext >= max(0.004, 0.12 * mag_cruce):
                return _pico_subpixel(g_neg, idx_ext)

        return _pico_subpixel(g_neg, idx_cruce)

    else:
        fondo_local = float(np.median(perfil_suave[max(0, n - 15) :]))
        rango_local = max(fondo_local - p_min, 1e-6)
        umbral_salida = fondo_local - 0.06 * rango_local
        umbral_cruce = p_min + 0.50 * rango_local

        cruces = np.where(perfil_suave < umbral_cruce)[0]
        if len(cruces) == 0:
            return None
        x_cruce = int(cruces[-1])

        salidas = np.where(perfil_suave[x_cruce:] < umbral_salida)[0]
        x_ref = (x_cruce + int(salidas[-1])) if len(salidas) > 0 else x_cruce

        g_pos = grad
        a0 = max(2, x_cruce - 25)
        a1 = min(n - 3, x_cruce + 25)
        idx_cruce = a0 + int(np.argmax(g_pos[a0 : a1 + 1]))
        mag_cruce = float(g_pos[idx_cruce])

        # Buscar joroba especular brillante posterior a x_cruce (simétrico lado derecho)
        j0 = min(n - 16, x_cruce + 10)
        j1 = min(n - 15, x_cruce + 95)
        if j1 > j0 + 8:
            x_peak = j0 + int(np.argmax(perfil_suave[j0:j1]))
            peak_val = float(perfil_suave[x_peak])
            s0 = x_peak
            s1 = min(n - 4, x_peak + 18)
            x_bajada = s0 + int(np.argmin(grad[s0:s1]))
            mag_bajada = float(-grad[x_bajada])
            fp0 = min(n - 1, x_bajada + 10)
            fp1 = min(n, x_bajada + 36)
            if fp1 > fp0:
                fondo_prev = float(np.median(perfil_suave[fp0:fp1]))
                if (
                    mag_bajada >= 0.010
                    and (peak_val - fondo_prev) >= 0.035 * rango_local
                ):
                    m0 = x_bajada
                    m1 = min(n - 2, x_bajada + 16)
                    if m1 > m0:
                        idx_muesca = m0 + int(np.argmax(g_pos[m0:m1]))
                        mag_muesca = float(g_pos[idx_muesca])
                        if mag_muesca >= 0.002:
                            return _pico_subpixel(g_pos, idx_muesca)

        if x_ref - x_cruce > 15:
            b0 = max(2, x_ref - 14)
            b1 = min(n - 3, x_ref + 12)
            idx_ext = b0 + int(np.argmax(g_pos[b0 : b1 + 1]))
            mag_ext = float(g_pos[idx_ext])
            es_pico_local = (
                b0 < idx_ext < b1
                and g_pos[idx_ext] >= g_pos[idx_ext - 1]
                and g_pos[idx_ext] >= g_pos[idx_ext + 1]
            )
            tiene_valle = (
                idx_ext - idx_cruce > 4
                and float(np.min(g_pos[idx_cruce + 1 : idx_ext])) <= 0.65 * mag_ext
            )
            if es_pico_local and tiene_valle and mag_ext >= max(0.004, 0.12 * mag_cruce):
                return _pico_subpixel(g_pos, idx_ext)

        return _pico_subpixel(g_pos, idx_cruce)


def _ajustar_recta_robusta(
    ys: List[float],
    xs: List[float],
    y_centro: float,
    max_pendiente_ransac: float = 0.06,
    tol_inlier_px: float = 3.0,
) -> Optional[ResultadoBorde]:
    """
    Ajusta una recta vertical robusta x(y) = x0 + m * (y - y_centro) mediante
    consenso exhaustivo acotado (RANSAC determinista sobre pares de franjas con
    |m| <= max_pendiente_ransac) para descartar incluso bultos grandes de óxido
    (hasta ~40% de la altura), seguido de refinamiento OLS sobre inliers.
    """
    n = len(xs)
    if n < 3:
        return None

    y_arr = np.asarray(ys, dtype=np.float64)
    x_arr = np.asarray(xs, dtype=np.float64)
    dy_arr = y_arr - y_centro

    mejor_inliers = None
    mejor_n = -1
    mejor_score = float("inf")

    # Evaluar todos los pares de franjas separados verticalmente (n <= 25 -> <= 300 pares, < 0.2 ms)
    for i in range(n):
        for j in range(i + 1, n):
            dy = dy_arr[j] - dy_arr[i]
            if abs(dy) < 20.0:
                continue
            m_cand = (x_arr[j] - x_arr[i]) / dy
            if abs(m_cand) > max_pendiente_ransac:
                continue
            x0_cand = x_arr[i] - m_cand * dy_arr[i]
            res = np.abs(x_arr - (x0_cand + m_cand * dy_arr))
            inl = res <= tol_inlier_px
            cnt = int(np.sum(inl))
            score = float(np.sum(res[inl])) if cnt > 0 else float("inf")
            if cnt > mejor_n or (cnt == mejor_n and score < mejor_score):
                mejor_n = cnt
                mejor_score = score
                mejor_inliers = inl

    # Fallback si ningún par cumplió separación vertical (ej. una sola banda PWM estrecha)
    if mejor_inliers is None or mejor_n < 3:
        x0_med = float(np.median(x_arr))
        res = np.abs(x_arr - x0_med)
        mejor_inliers = res <= tol_inlier_px
        mejor_n = int(np.sum(mejor_inliers))
        if mejor_n < 3:
            return None

    # Refinamiento OLS sobre los inliers del mejor consenso
    y_in = dy_arr[mejor_inliers]
    x_in = x_arr[mejor_inliers]
    if len(x_in) >= 3 and (np.max(y_in) - np.min(y_in)) >= 40.0:
        A = np.column_stack([np.ones_like(y_in), y_in])
        coef, _, _, _ = np.linalg.lstsq(A, x_in, rcond=None)
        x0_final = float(coef[0])
        m_final = float(coef[1])
    else:
        m_final = 0.0
        x0_final = float(np.median(x_in))

    # Recalcular inliers finales alrededor de la recta refinada
    res_all = np.abs(x_arr - (x0_final + m_final * dy_arr))
    inliers_final = res_all <= max(tol_inlier_px, 2.5)
    if int(np.sum(inliers_final)) < 3:
        return None

    res_inliers = x_arr[inliers_final] - (x0_final + m_final * dy_arr[inliers_final])
    sigma_final = float(np.std(res_inliers)) if len(res_inliers) > 1 else 0.0

    return ResultadoBorde(
        x_en_centro=x0_final,
        pendiente=m_final,
        sigma_px=sigma_final,
        n_franjas_total=n,
        n_inliers=int(np.sum(inliers_final)),
        puntos_y=list(ys),
        puntos_x=list(xs),
        es_inlier=[bool(v) for v in inliers_final],
    )


def _extraer_franjas_validas(mascara_filas: np.ndarray, alto_franja: int = 12) -> List[np.ndarray]:
    """
    Agrupa los índices de filas iluminadas en mini-franjas contiguas sin cruzar
    bandas negras de PWM.
    """
    franjas: List[np.ndarray] = []
    indices = np.where(mascara_filas)[0]
    if len(indices) == 0:
        return franjas

    # Separar en bloques contiguos (saltos > 2 filas)
    cortes = np.where(np.diff(indices) > 2)[0] + 1
    bloques = np.split(indices, cortes)

    for bloque in bloques:
        if len(bloque) < 6:
            continue
        n_sub = max(1, len(bloque) // alto_franja)
        sub_bloques = np.array_split(bloque, n_sub)
        for sb in sub_bloques:
            if len(sb) >= 5:
                franjas.append(sb)
    return franjas


def analizar_imagen_bytes(
    datos: bytes,
    ruta_virtual: str = "",
    ancho_nominal_px: Optional[float] = None,
    min_filas_validas: int = 18,
    max_pendiente: float = 0.06,
    max_sigma_px: float = 4.5,
) -> ResultadoDeteccion:
    """Analiza una fotografía desde bytes en memoria (ej. entrada de un archivo ZIP)."""
    if not datos:
        return ResultadoDeteccion(
            ruta=ruta_virtual,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="archivo_vacio_o_corrupto",
        )
    try:
        arr = np.frombuffer(datos, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    except Exception:
        img = None
    return analizar_imagen_array(
        img=img,
        ruta_virtual=ruta_virtual,
        ancho_nominal_px=ancho_nominal_px,
        min_filas_validas=min_filas_validas,
        max_pendiente=max_pendiente,
        max_sigma_px=max_sigma_px,
    )


def analizar_imagen(
    ruta: str,
    ancho_nominal_px: Optional[float] = None,
    min_filas_validas: int = 18,
    max_pendiente: float = 0.06,
    max_sigma_px: float = 4.5,
) -> ResultadoDeteccion:
    """
    Analiza una fotografía de coordinómetro óptico desde disco y estima la posición 1D del cable.
    """
    img = _leer_imagen_unicode(ruta)
    return analizar_imagen_array(
        img=img,
        ruta_virtual=ruta,
        ancho_nominal_px=ancho_nominal_px,
        min_filas_validas=min_filas_validas,
        max_pendiente=max_pendiente,
        max_sigma_px=max_sigma_px,
    )


def analizar_imagen_array(
    img: Optional[np.ndarray],
    ruta_virtual: str = "",
    ancho_nominal_px: Optional[float] = None,
    min_filas_validas: int = 18,
    max_pendiente: float = 0.06,
    max_sigma_px: float = 4.5,
) -> ResultadoDeteccion:
    """
    Analiza una fotografía (array BGR de OpenCV) y estima la posición 1D del cable.

    Parámetros:
        img: Imagen BGR (o None si falló la decodificación).
        ruta_virtual: Identificador o ruta de la imagen para trazabilidad.
        ancho_nominal_px: Ancho esperado del cable en px para proyectar x_centro
            cuando la foto es uniborde (opcional).
        min_filas_validas: Mínimo de filas iluminadas requeridas tras filtrar PWM.
        max_pendiente: Pendiente máxima |dx/dy| permitida (rechaza blooming/campanas).
        max_sigma_px: Dispersión residual máxima entre franjas (px).
    """
    ruta = ruta_virtual
    if img is None:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="archivo_vacio_o_corrupto",
        )

    alto, ancho = img.shape[:2]
    y_centro = alto / 2.0
    gris = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)

    # 1. Descarte temprano de fallos de iluminación (negra / quemada total)
    p95_global = float(np.percentile(gris, 95))
    p05_global = float(np.percentile(gris, 5))

    if p95_global < 12.0:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="imagen_negra_sin_iluminacion",
        )

    if p05_global > 240.0:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="sobreexposicion_total",
        )

    # 2. Selección de filas iluminadas (inmune a bandas negras de PWM)
    fondo_fila = np.percentile(gris, 90, axis=1)
    min_fila = np.percentile(gris, 5, axis=1)
    fondo_ref = float(np.percentile(fondo_fila, 95))

    umbral_ilum = max(10.0, 0.45 * fondo_ref)
    # Descarta filas oscuras por PWM y filas completamente quemadas (blooming)
    mascara_filas = (fondo_fila >= umbral_ilum) & (min_fila < 245.0)
    n_validas = int(np.sum(mascara_filas))
    filas_pct = 100.0 * n_validas / float(alto)

    if n_validas < min_filas_validas:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="filas_iluminadas_insuficientes",
            filas_validas_pct=filas_pct,
            mascara_filas=mascara_filas,
        )

    # 3. Normalización relativa por fila y perfil 1D global
    filas_norm = gris[mascara_filas] / np.maximum(fondo_fila[mascara_filas, None], 1.0)
    filas_norm = np.clip(filas_norm, 0.0, 1.2)
    perfil_global = np.median(filas_norm, axis=0).astype(np.float32)
    perfil_suave = _suavizar_gauss_1d(perfil_global, sigma=2.2)
    grad_global = np.gradient(perfil_suave)

    p_max = float(np.percentile(perfil_suave, 95))
    p_min = float(np.percentile(perfil_suave, 5))
    contraste_rel = p_max - p_min
    contraste_abs = contraste_rel * float(np.median(fondo_fila[mascara_filas]))

    # Descarte de lente empañado / condensación total / sin cable
    if contraste_rel < 0.16 or contraste_abs < 6.0 or float(np.max(np.abs(grad_global))) < 0.004:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="bajo_contraste_o_lente_empanado",
            filas_validas_pct=filas_pct,
            contraste_rel=contraste_rel,
            contraste_abs=contraste_abs,
            mascara_filas=mascara_filas,
            perfil_1d=perfil_suave,
            gradiente_1d=grad_global,
        )

    # 4. Detección de mesetas de fondo izquierdo y derecho (tolerante a viñeteo asimétrico)
    umbral_fondo = p_min + 0.30 * contraste_rel
    borde_izq_margen = float(np.median(perfil_suave[:6]))
    borde_der_margen = float(np.median(perfil_suave[-6:]))

    fondo_izq_valido = borde_izq_margen >= umbral_fondo
    fondo_der_valido = borde_der_margen >= umbral_fondo

    if not fondo_izq_valido and not fondo_der_valido:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="sin_fondo_claro_en_margenes",
            filas_validas_pct=filas_pct,
            contraste_rel=contraste_rel,
            contraste_abs=contraste_abs,
            mascara_filas=mascara_filas,
            perfil_1d=perfil_suave,
            gradiente_1d=grad_global,
        )

    x_guia_izq = (
        _localizar_borde_externo_global(perfil_suave, grad_global, "izq", p_min, p_max)
        if fondo_izq_valido
        else None
    )
    x_guia_der = (
        _localizar_borde_externo_global(perfil_suave, grad_global, "der", p_min, p_max)
        if fondo_der_valido
        else None
    )

    # Si ambos bordes parecen existir pero están invertidos o pegados (<35 px), descartar el débil
    if x_guia_izq is not None and x_guia_der is not None:
        if x_guia_der - x_guia_izq < 35.0:
            g_l = float(-grad_global[int(round(x_guia_izq))])
            g_r = float(grad_global[int(round(x_guia_der))])
            if g_l >= g_r:
                x_guia_der = None
                fondo_der_valido = False
            else:
                x_guia_izq = None
                fondo_izq_valido = False

    # 5. Refinamiento subpíxel por mini-franjas + recta robusta en y = H/2
    franjas = _extraer_franjas_validas(mascara_filas, alto_franja=12)

    ys_izq: List[float] = []
    xs_izq: List[float] = []
    ys_der: List[float] = []
    xs_der: List[float] = []

    for f_idx in franjas:
        y_k = float(np.mean(f_idx))
        bloque_norm = gris[f_idx] / np.maximum(fondo_fila[f_idx, None], 1.0)
        perfil_k = np.median(np.clip(bloque_norm, 0.0, 1.2), axis=0).astype(np.float32)

        if x_guia_izq is not None:
            xl_k, mag_l = _detectar_borde_en_perfil(perfil_k, "izq", x_guia=x_guia_izq, ventana=18)
            if xl_k is not None and mag_l >= 0.003:
                ys_izq.append(y_k)
                xs_izq.append(xl_k)

        if x_guia_der is not None:
            xr_k, mag_r = _detectar_borde_en_perfil(perfil_k, "der", x_guia=x_guia_der, ventana=18)
            if xr_k is not None and mag_r >= 0.003:
                ys_der.append(y_k)
                xs_der.append(xr_k)

    min_inliers_req = max(3, int(round(0.30 * len(franjas))))
    res_izq = _ajustar_recta_robusta(ys_izq, xs_izq, y_centro, max_pendiente_ransac=max_pendiente) if ys_izq else None
    res_der = _ajustar_recta_robusta(ys_der, xs_der, y_centro, max_pendiente_ransac=max_pendiente) if ys_der else None

    # Validación geométrica de cada borde (rechaza blooming / campanas / bordes sin consenso)
    if res_izq is not None:
        if (
            abs(res_izq.pendiente) > max_pendiente
            or res_izq.sigma_px > max_sigma_px
            or res_izq.n_inliers < min_inliers_req
        ):
            res_izq = None

    if res_der is not None:
        if (
            abs(res_der.pendiente) > max_pendiente
            or res_der.sigma_px > max_sigma_px
            or res_der.n_inliers < min_inliers_req
        ):
            res_der = None

    if res_izq is None and res_der is None:
        return ResultadoDeteccion(
            ruta=ruta,
            estado="INVALIDA",
            modo="NINGUNO",
            motivo_rechazo="geometria_no_vertical_o_borde_inestable",
            filas_validas_pct=filas_pct,
            contraste_rel=contraste_rel,
            contraste_abs=contraste_abs,
            fondo_izq_valido=fondo_izq_valido,
            fondo_der_valido=fondo_der_valido,
            mascara_filas=mascara_filas,
            perfil_1d=perfil_suave,
            gradiente_1d=grad_global,
        )

    # 6. Consolidación del resultado y modo (AMBOS / SOLO_IZQ / SOLO_DER)
    if res_izq is not None and res_der is not None:
        ancho_medido = res_der.x_en_centro - res_izq.x_en_centro
        if ancho_medido < 35.0 or ancho_medido > (ancho - 10):
            return ResultadoDeteccion(
                ruta=ruta,
                estado="INVALIDA",
                modo="NINGUNO",
                motivo_rechazo=f"ancho_fuera_de_rango_{ancho_medido:.1f}px",
                filas_validas_pct=filas_pct,
                contraste_rel=contraste_rel,
                contraste_abs=contraste_abs,
                fondo_izq_valido=fondo_izq_valido,
                fondo_der_valido=fondo_der_valido,
                borde_izq=res_izq,
                borde_der=res_der,
                mascara_filas=mascara_filas,
                perfil_1d=perfil_suave,
                gradiente_1d=grad_global,
            )

        x_c = 0.5 * (res_izq.x_en_centro + res_der.x_en_centro)
        pend = 0.5 * (res_izq.pendiente + res_der.pendiente) * 100.0
        sig = max(res_izq.sigma_px, res_der.sigma_px)
        return ResultadoDeteccion(
            ruta=ruta,
            estado="OK",
            modo="AMBOS",
            x_izq=res_izq.x_en_centro,
            x_der=res_der.x_en_centro,
            x_centro=x_c,
            ancho_px=ancho_medido,
            pendiente_px_100=pend,
            sigma_borde_px=sig,
            filas_validas_pct=filas_pct,
            contraste_rel=contraste_rel,
            contraste_abs=contraste_abs,
            fondo_izq_valido=fondo_izq_valido,
            fondo_der_valido=fondo_der_valido,
            borde_izq=res_izq,
            borde_der=res_der,
            mascara_filas=mascara_filas,
            perfil_1d=perfil_suave,
            gradiente_1d=grad_global,
        )

    if res_izq is not None:
        x_c = (res_izq.x_en_centro + 0.5 * ancho_nominal_px) if ancho_nominal_px else None
        return ResultadoDeteccion(
            ruta=ruta,
            estado="OK",
            modo="SOLO_IZQ",
            x_izq=res_izq.x_en_centro,
            x_centro=x_c,
            pendiente_px_100=res_izq.pendiente * 100.0,
            sigma_borde_px=res_izq.sigma_px,
            filas_validas_pct=filas_pct,
            contraste_rel=contraste_rel,
            contraste_abs=contraste_abs,
            fondo_izq_valido=fondo_izq_valido,
            fondo_der_valido=fondo_der_valido,
            borde_izq=res_izq,
            mascara_filas=mascara_filas,
            perfil_1d=perfil_suave,
            gradiente_1d=grad_global,
        )

    # res_der is not None
    x_c = (res_der.x_en_centro - 0.5 * ancho_nominal_px) if ancho_nominal_px else None
    return ResultadoDeteccion(
        ruta=ruta,
        estado="OK",
        modo="SOLO_DER",
        x_der=res_der.x_en_centro,
        x_centro=x_c,
        pendiente_px_100=res_der.pendiente * 100.0,
        sigma_borde_px=res_der.sigma_px,
        filas_validas_pct=filas_pct,
        contraste_rel=contraste_rel,
        contraste_abs=contraste_abs,
        fondo_izq_valido=fondo_izq_valido,
        fondo_der_valido=fondo_der_valido,
        borde_der=res_der,
        mascara_filas=mascara_filas,
        perfil_1d=perfil_suave,
        gradiente_1d=grad_global,
    )
