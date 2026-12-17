#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ==============================================================================
# Herramienta de Migración y Organización de Fotos de Coordinómetros (Windows 11)
# Proyecto: RSA-Analisis-Datos
# Red Sísmica del Austro (RSA) - Universidad de Cuenca
# ==============================================================================
# Función:
#   1. Escanea fotos históricas en modo árbol completo (lote: <LADO>/<ESTACION>/...)
#      o en modo carpeta única.
#   2. Convierte nombres legacy (ej: '2023-01-01 00_00_10.559391.jpg') al estándar:
#      '<ESTACION>_YYYYMMDD_HHMMSS.jpg' (ej: 'DER-N2-X_20230101_000010.jpg').
#   3. Organiza las fotos siguiendo la jerarquía del concentrador:
#      <DESTINO>/<LADO>/<ESTACION>/<AÑO>/<AÑO-MES>/<ESTACION>_YYYYMMDD_HHMMSS.jpg
#      (con opción de empaquetar directamente en <AÑO>/<AÑO-MES>.zip mediante
#      --empaquetar-zip o la Opción 2 del menú).
#   4. Soporta modos Copiar y Mover, detección de duplicados por SHA-256,
#      simulación (--dry-run) y salida detallada (--verbose).
# ==============================================================================

import argparse
import hashlib
import os
import re
import shutil
import sys

# Patrón de estación canónica: DER-N2-X, IZQ-N1-Y, etc.
PATRON_ESTACION = re.compile(r"^(DER|IZQ)-N\d+-[XY]$", re.IGNORECASE)

# Patrón legacy con fecha y hora:
#   "2023-01-01 00_00_10.559391.jpg"
#   "2023-02-24 14:00:10.710880.jpg"
#   "2023-02-24_14-00-10.jpg"
PATRON_LEGACY = re.compile(
    r"^(\d{4})[-_](\d{2})[-_](\d{2})[ _T](\d{2})[-_:](\d{2})[-_:](\d{2})(?:\.\d+)?\.([a-zA-Z0-9]+)$"
)

# Patrón estándar:
#   "DER-N2-X_20230101_000010.jpg" o "DER-N2-X_20230101_000010_1.jpg"
PATRON_ESTANDAR = re.compile(
    r"^([A-Za-z0-9\-]+)_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(_\d+)?\.([a-zA-Z0-9]+)$"
)

# Patrón para omitir carpetas de años/meses al buscar carpetas 'inbox' en modo rápido
PATRON_CARPETA_PERIODO = re.compile(r"^\d{4}(?:-\d{2})?$")

EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".bmp"}

# Subcarpetas ignoradas por defecto durante el escaneo (procesamiento temporal, control de versiones, etc.)
CARPETAS_EXCLUIDAS_DEFECTO = {"tmp", "temp", ".git", "__pycache__"}


def limpiar_ruta_usuario(texto):
    """Elimina espacios y comillas (comunes al pegar rutas o arrastrar en Windows)."""
    return texto.strip().strip('"').strip("'").strip()


def obtener_lado(estacion):
    """Infiere el margen (DER o IZQ) a partir del identificador de estación."""
    est_upper = estacion.upper()
    if est_upper.startswith("DER"):
        return "DER"
    if est_upper.startswith("IZQ"):
        return "IZQ"
    return "OTROS"


def inferir_estacion_desde_ruta(ruta_archivo, dir_raiz):
    """Busca un segmento con formato de estación canónica en la ruta relativa o en dir_raiz."""
    try:
        rel = os.path.relpath(os.path.dirname(ruta_archivo), dir_raiz)
    except ValueError:
        rel = ""

    for parte in rel.replace("\\", "/").split("/"):
        if PATRON_ESTACION.match(parte):
            return parte.upper()

    base_raiz = os.path.basename(os.path.abspath(dir_raiz))
    if PATRON_ESTACION.match(base_raiz):
        return base_raiz.upper()
    return None


def calcular_sha256(ruta_archivo):
    """Calcula el hash SHA-256 de un archivo leyendo por bloques de 64 KB."""
    h = hashlib.sha256()
    with open(ruta_archivo, "rb") as f:
        while True:
            bloque = f.read(65536)
            if not bloque:
                break
            h.update(bloque)
    return h.hexdigest()


def archivos_son_identicos(ruta_a, ruta_b):
    """Verifica si dos archivos tienen exactamente el mismo tamaño y contenido."""
    try:
        if os.path.getsize(ruta_a) != os.path.getsize(ruta_b):
            return False
        return calcular_sha256(ruta_a) == calcular_sha256(ruta_b)
    except OSError:
        return False


def son_misma_ruta(ruta_a, ruta_b):
    """Compara rutas normalizadas considerando insensibilidad a mayúsculas en Windows."""
    return os.path.normcase(os.path.abspath(ruta_a)) == os.path.normcase(os.path.abspath(ruta_b))


def es_mismo_volumen(ruta_a, ruta_b):
    """Determina si dos rutas pertenecen a la misma unidad o sistema de archivos."""
    abs_a = os.path.abspath(ruta_a)
    abs_b = os.path.abspath(ruta_b)

    if os.name == "nt":
        drive_a, _ = os.path.splitdrive(abs_a)
        drive_b, _ = os.path.splitdrive(abs_b)
        if drive_a and drive_b:
            return drive_a.lower() == drive_b.lower()

    # Fallback POSIX / rutas UNC: buscar ancestro existente más cercano
    def ancestro_existente(ruta):
        actual = ruta
        while not os.path.exists(actual):
            padre = os.path.dirname(actual)
            if padre == actual:
                break
            actual = padre
        return actual

    try:
        return os.stat(ancestro_existente(abs_a)).st_dev == os.stat(ancestro_existente(abs_b)).st_dev
    except OSError:
        return False


def resolver_destino_unico(dir_destino, nombre_base, extension, ruta_origen):
    """
    Determina la ruta destino evitando sobreescrituras y detectando duplicados.
    Retorna: (nombre_final, ruta_final, estado)
      estado in ("ok", "mismo_archivo", "duplicado")
    """
    candidato = f"{nombre_base}.{extension}"
    ruta_candidata = os.path.join(dir_destino, candidato)

    if son_misma_ruta(ruta_origen, ruta_candidata):
        return candidato, ruta_candidata, "mismo_archivo"

    if not os.path.exists(ruta_candidata):
        return candidato, ruta_candidata, "ok"

    if archivos_son_identicos(ruta_origen, ruta_candidata):
        return candidato, ruta_candidata, "duplicado"

    contador = 1
    while True:
        candidato = f"{nombre_base}_{contador}.{extension}"
        ruta_candidata = os.path.join(dir_destino, candidato)
        if son_misma_ruta(ruta_origen, ruta_candidata):
            return candidato, ruta_candidata, "mismo_archivo"
        if not os.path.exists(ruta_candidata):
            return candidato, ruta_candidata, "ok"
        if archivos_son_identicos(ruta_origen, ruta_candidata):
            return candidato, ruta_candidata, "duplicado"
        contador += 1


def transferir_archivo_seguro(ruta_origen, ruta_destino, copiar=False, dry_run=False):
    """
    Copia o mueve un archivo de forma segura garantizando integridad.
    - En modo copiar: copia a .tmp, verifica tamaño y renombra atómicamente.
    - En modo mover en mismo volumen: os.rename() atómico.
    - En modo mover entre volúmenes: copia a .tmp, verifica tamaño, borra origen y renombra .tmp.
    """
    if dry_run:
        return True, "Simulación exitosa"

    if son_misma_ruta(ruta_origen, ruta_destino):
        return True, "Origen y destino son idénticos"

    try:
        os.makedirs(os.path.dirname(ruta_destino), exist_ok=True)

        if not copiar and es_mismo_volumen(ruta_origen, ruta_destino):
            os.rename(ruta_origen, ruta_destino)
            return True, "Movido atómicamente"

        ruta_tmp = ruta_destino + ".tmp"
        shutil.copy2(ruta_origen, ruta_tmp)

        tam_orig = os.path.getsize(ruta_origen)
        tam_tmp = os.path.getsize(ruta_tmp)

        if tam_orig != tam_tmp:
            if os.path.exists(ruta_tmp):
                os.remove(ruta_tmp)
            return False, f"Error de integridad: tamaño temporal ({tam_tmp}) != original ({tam_orig})"

        if copiar:
            os.replace(ruta_tmp, ruta_destino)
            return True, "Copiado con verificación"

        os.remove(ruta_origen)
        os.replace(ruta_tmp, ruta_destino)
        return True, "Transferido entre volúmenes con verificación"
    except Exception as e:
        return False, f"Excepción durante transferencia: {e}"


def analizar_nombre_foto(nombre_archivo, estacion_forzada=None):
    """
    Analiza un nombre de archivo de imagen.
    Retorna un diccionario con metadatos o None si no coincide con ningún patrón conocido:
      {
        "tipo": "legacy" | "estandar",
        "estacion": str,
        "ano": str,
        "mes": str,
        "nombre_base": str,
        "extension": str,
      }
    """
    _, ext_raw = os.path.splitext(nombre_archivo)
    ext_lower = ext_raw.lower().lstrip(".")
    if "." + ext_lower not in EXTENSIONES_IMAGEN:
        return None

    # Caso A: Ya tiene formato estándar (<ESTACION>_YYYYMMDD_HHMMSS[_N].jpg)
    match_std = PATRON_ESTANDAR.match(nombre_archivo)
    if match_std:
        est = (estacion_forzada or match_std.group(1)).upper()
        ano = match_std.group(2)
        mes = match_std.group(3)
        dia = match_std.group(4)
        hor = match_std.group(5)
        minuto = match_std.group(6)
        seg = match_std.group(7)
        sufijo = match_std.group(8) or ""
        nombre_base = f"{est}_{ano}{mes}{dia}_{hor}{minuto}{seg}{sufijo}"
        return {
            "tipo": "estandar",
            "estacion": est,
            "ano": ano,
            "mes": mes,
            "nombre_base": nombre_base,
            "extension": ext_lower,
        }

    # Caso B: Formato legacy (YYYY-MM-DD HH_MM_SS[.ffffff].jpg)
    match_leg = PATRON_LEGACY.match(nombre_archivo)
    if match_leg:
        if not estacion_forzada:
            return None
        est = estacion_forzada.upper()
        ano = match_leg.group(1)
        mes = match_leg.group(2)
        dia = match_leg.group(3)
        hor = match_leg.group(4)
        minuto = match_leg.group(5)
        seg = match_leg.group(6)
        nombre_base = f"{est}_{ano}{mes}{dia}_{hor}{minuto}{seg}"
        return {
            "tipo": "legacy",
            "estacion": est,
            "ano": ano,
            "mes": mes,
            "nombre_base": nombre_base,
            "extension": ext_lower,
        }

    return None


def recolectar_archivos(dir_origen, recursivo=True, excluir_carpetas=None):
    """
    Retorna una lista ordenada de rutas absolutas de archivos en dir_origen,
    omitiendo subcarpetas cuyo nombre figure en excluir_carpetas (insensible a mayúsculas).
    """
    excl = (
        CARPETAS_EXCLUIDAS_DEFECTO
        if excluir_carpetas is None
        else {c.strip().lower() for c in excluir_carpetas if c.strip()}
    )
    archivos = []
    if recursivo:
        for raiz, dirs, ficheros in os.walk(dir_origen):
            dirs[:] = sorted(d for d in dirs if d.lower() not in excl)
            for nombre in sorted(ficheros):
                archivos.append(os.path.join(raiz, nombre))
    else:
        for nombre in sorted(os.listdir(dir_origen)):
            ruta = os.path.join(dir_origen, nombre)
            if os.path.isfile(ruta):
                archivos.append(ruta)
    return archivos


def recolectar_archivos_inbox(dir_origen, excluir_carpetas=None):
    """
    Localiza únicamente las subcarpetas 'inbox' bajo dir_origen sin recorrer
    carpetas de años/meses (YYYY o YYYY-MM) ni carpetas excluidas.
    Retorna: (archivos, carpetas_inbox)
    """
    excl = (
        CARPETAS_EXCLUIDAS_DEFECTO
        if excluir_carpetas is None
        else {c.strip().lower() for c in excluir_carpetas if c.strip()}
    )
    carpetas_inbox = []

    if os.path.basename(os.path.abspath(dir_origen)).lower() == "inbox":
        carpetas_inbox.append(os.path.abspath(dir_origen))
    else:
        for raiz, dirs, _ in os.walk(dir_origen):
            siguientes = []
            for d in sorted(dirs):
                d_low = d.lower()
                if d_low == "inbox":
                    carpetas_inbox.append(os.path.join(raiz, d))
                elif d_low in excl or PATRON_CARPETA_PERIODO.match(d):
                    continue
                else:
                    siguientes.append(d)
            dirs[:] = siguientes

    archivos = []
    for carpeta in carpetas_inbox:
        archivos.extend(recolectar_archivos(carpeta, recursivo=True, excluir_carpetas=excl))
    return archivos, carpetas_inbox


def limpiar_carpetas_vacias(dir_raiz, excluir_carpetas=None):
    """Elimina subdirectorios que quedaron vacíos tras mover archivos (sin tocar dir_raiz ni excluidas)."""
    excl = (
        CARPETAS_EXCLUIDAS_DEFECTO
        if excluir_carpetas is None
        else {c.strip().lower() for c in excluir_carpetas if c.strip()}
    )
    eliminadas = 0
    for raiz, dirs, ficheros in os.walk(dir_raiz, topdown=False):
        if son_misma_ruta(raiz, dir_raiz):
            continue
        if os.path.basename(raiz).lower() in excl:
            continue
        try:
            if not os.listdir(raiz):
                os.rmdir(raiz)
                eliminadas += 1
        except OSError:
            pass
    return eliminadas


def procesar_migracion(
    dir_origen,
    dir_destino,
    modo="arbol",
    estacion=None,
    recursivo=True,
    copiar=False,
    plano=False,
    dry_run=False,
    verbose=False,
    excluir_carpetas=None,
):
    """Ejecuta la migración y organización de fotografías de coordinómetros."""
    dir_origen = os.path.abspath(dir_origen)
    dir_destino = os.path.abspath(dir_destino)
    excl = (
        CARPETAS_EXCLUIDAS_DEFECTO
        if excluir_carpetas is None
        else {c.strip().lower() for c in excluir_carpetas if c.strip()}
    )

    if modo in ("arbol", "inbox"):
        recursivo = True

    etiquetas_modo = {
        "inbox": "Solo carpetas inbox (uso recurrente)",
        "arbol": "Árbol completo (lote)",
        "carpeta": "Carpeta única",
    }

    print("=" * 74)
    print("  MIGRACIÓN Y ORGANIZACIÓN DE FOTOS DE COORDINÓMETROS (RSA)")
    print("=" * 74)
    print(f"  Modo alcance   : {etiquetas_modo.get(modo, modo)}")
    if estacion:
        print(f"  Estación       : {estacion.upper()}")
    print(f"  Dir. Origen    : {dir_origen}")
    print(f"  Dir. Destino   : {dir_destino}")
    print(f"  Estructura     : {'Plana (sin subcarpetas)' if plano else '<LADO>/<ESTACION>/<AÑO>/<AÑO-MES>/'}")
    print(f"  Operación      : {'COPIAR (conserva origen)' if copiar else 'MOVER (reorganiza)'}")
    print(f"  Excluidas      : {', '.join(sorted(excl)) if excl else '(ninguna)'}")
    print(f"  Ejecución      : {'SIMULACIÓN (--dry-run)' if dry_run else 'REAL'}")
    print("=" * 74)

    if not os.path.isdir(dir_origen):
        print(f"[ERROR] El directorio de origen no existe o no es válido: {dir_origen}", file=sys.stderr)
        return 1

    if modo == "carpeta" and not estacion:
        print("[ERROR] En modo carpeta única debe especificar --estacion (ej: DER-N2-X).", file=sys.stderr)
        return 1

    carpetas_inbox = []
    if modo == "inbox":
        archivos, carpetas_inbox = recolectar_archivos_inbox(dir_origen, excluir_carpetas=excl)
        print(f"[INFO] Carpetas 'inbox' detectadas     : {len(carpetas_inbox)}")
    else:
        archivos = recolectar_archivos(dir_origen, recursivo=recursivo, excluir_carpetas=excl)
    total_archivos = len(archivos)
    print(f"[INFO] Archivos encontrados para analizar: {total_archivos}")

    if total_archivos == 0:
        print("[INFO] No se encontraron archivos en el directorio de origen.")
        return 0

    contadores = {
        "migrados_legacy": 0,
        "reubicados_estandar": 0,
        "ya_en_destino": 0,
        "duplicados_omitidos": 0,
        "omitidos_otros": 0,
        "sin_estacion": 0,
        "errores": 0,
    }
    estaciones_vistas = set()

    for idx, ruta_orig in enumerate(archivos, 1):
        nombre_archivo = os.path.basename(ruta_orig)
        _, ext_raw = os.path.splitext(nombre_archivo)
        if ext_raw.lower() not in EXTENSIONES_IMAGEN:
            contadores["omitidos_otros"] += 1
            if verbose:
                print(f"  [OMITIDO] No es imagen: {nombre_archivo}")
            continue

        # Resolver estación para este archivo
        est_archivo = estacion.upper() if estacion else inferir_estacion_desde_ruta(ruta_orig, dir_origen)

        meta = analizar_nombre_foto(nombre_archivo, estacion_forzada=est_archivo)
        if not meta:
            if not est_archivo and PATRON_LEGACY.match(nombre_archivo):
                contadores["sin_estacion"] += 1
                if verbose:
                    print(f"  [SIN_ESTACIÓN] No se pudo inferir estación para: {ruta_orig}")
            else:
                contadores["omitidos_otros"] += 1
                if verbose:
                    print(f"  [OMITIDO] Formato no reconocido: {nombre_archivo}")
            continue

        est_final = meta["estacion"]
        estaciones_vistas.add(est_final)
        lado = obtener_lado(est_final)

        if plano:
            carpeta_dest = dir_destino
        else:
            carpeta_dest = os.path.join(
                dir_destino,
                lado,
                est_final,
                meta["ano"],
                f"{meta['ano']}-{meta['mes']}",
            )

        nuevo_nombre, ruta_dest, estado = resolver_destino_unico(
            carpeta_dest, meta["nombre_base"], meta["extension"], ruta_orig
        )

        if estado == "mismo_archivo":
            contadores["ya_en_destino"] += 1
            if verbose:
                print(f"  [YA_OK] {nombre_archivo}")
            continue

        if estado == "duplicado":
            contadores["duplicados_omitidos"] += 1
            if verbose:
                print(f"  [DUPLICADO] Idéntico a {nuevo_nombre}, omitido: {ruta_orig}")
            continue

        ok, msg = transferir_archivo_seguro(ruta_orig, ruta_dest, copiar=copiar, dry_run=dry_run)
        if ok:
            if meta["tipo"] == "legacy":
                contadores["migrados_legacy"] += 1
            else:
                contadores["reubicados_estandar"] += 1

            procesados_ok = contadores["migrados_legacy"] + contadores["reubicados_estandar"]
            if verbose:
                rel_dest = os.path.relpath(ruta_dest, dir_destino)
                print(f"  [{idx}/{total_archivos}] {nombre_archivo} -> {rel_dest}")
            elif procesados_ok % 250 == 0:
                print(f"  ... procesadas {procesados_ok} fotos ({idx}/{total_archivos} revisados)")
        else:
            contadores["errores"] += 1
            print(f"  [ERROR] {nombre_archivo}: {msg}", file=sys.stderr)

    carpetas_limpiadas = 0
    if not dry_run and not copiar:
        if modo == "inbox":
            # Limpia solo subcarpetas vacías DENTRO de cada inbox, preservando la carpeta inbox raíz
            for carpeta_inbox in carpetas_inbox:
                carpetas_limpiadas += limpiar_carpetas_vacias(carpeta_inbox, excluir_carpetas=excl)
        else:
            carpetas_limpiadas = limpiar_carpetas_vacias(dir_origen, excluir_carpetas=excl)

    print("-" * 74)
    print("  RESUMEN DE MIGRACIÓN")
    print("-" * 74)
    if estaciones_vistas:
        print(f"  Estaciones procesadas               : {', '.join(sorted(estaciones_vistas))}")
    print(f"  Fotos legacy renombradas            : {contadores['migrados_legacy']}")
    print(f"  Fotos estándar reubicadas/copiadas  : {contadores['reubicados_estandar']}")
    print(f"  Fotos que ya estaban en destino     : {contadores['ya_en_destino']}")
    print(f"  Duplicados idénticos omitidos       : {contadores['duplicados_omitidos']}")
    print(f"  Archivos omitidos (no fotos/otros)  : {contadores['omitidos_otros']}")
    if contadores["sin_estacion"] > 0:
        print(f"  Fotos legacy sin estación inferible : {contadores['sin_estacion']}")
    print(f"  Errores encontrados                 : {contadores['errores']}")
    if carpetas_limpiadas > 0:
        print(f"  Subcarpetas vacías eliminadas       : {carpetas_limpiadas}")
    print("=" * 74)

    if dry_run:
        print("[DRY-RUN] Simulación completada. Ningún archivo fue alterado.")
    elif contadores["errores"] == 0:
        print("[OK] Proceso de migración finalizado exitosamente.")
    else:
        print("[ADVERTENCIA] Proceso finalizado con errores. Revise los mensajes anteriores.")

    return 0 if contadores["errores"] == 0 else 2


def _pedir_si_no(pregunta, defecto=True):
    sufijo = "[S/n]" if defecto else "[s/N]"
    resp = input(f"{pregunta} {sufijo}: ").strip().lower()
    if not resp:
        return defecto
    return resp in ("s", "si", "sí", "y", "yes")


def ejecutar_interactivo():
    """Flujo interactivo guiado para uso desde el menú de coordinómetros."""
    print("\n" + "=" * 74)
    print("  ASISTENTE: MIGRAR Y ORGANIZAR FOTOS DE COORDINÓMETROS")
    print("=" * 74)
    print("  Modos disponibles:")
    print("   1. Solo carpetas inbox    -> procesa <LADO>/<ESTACION>/inbox/ (uso recurrente)")
    print("   2. Árbol completo (lote)  -> escanea todo el árbol de fotos")
    print("   3. Carpeta única          -> una sola estación indicada manualmente")
    print("   0. Volver al menú")
    print("-" * 74)

    elec_modo = input("Seleccione el modo [1]: ").strip() or "1"
    if elec_modo == "0":
        return 0
    if elec_modo not in ("1", "2", "3"):
        print("[ERROR] Opción no válida.")
        return 1

    modo = {"1": "inbox", "2": "arbol", "3": "carpeta"}[elec_modo]

    origen = limpiar_ruta_usuario(
        input("\nRuta de la carpeta ORIGEN (puedes arrastrar la carpeta aquí):\n> ")
    )
    if not origen or not os.path.isdir(origen):
        print(f"[ERROR] La ruta de origen no es un directorio válido: {origen}")
        return 1

    estacion = None
    recursivo = True
    if modo == "carpeta":
        estacion = input("Identificador de estación (ej. DER-N2-X): ").strip().upper()
        if not estacion:
            print("[ERROR] Debe ingresar un identificador de estación.")
            return 1
        recursivo = _pedir_si_no("¿Incluir subcarpetas dentro del origen?", defecto=True)

    destino_raw = limpiar_ruta_usuario(
        input("\nRuta de la carpeta DESTINO (Enter para usar la misma ruta de origen):\n> ")
    )
    destino = destino_raw if destino_raw else origen

    op_defecto = "2" if (modo == "inbox" and son_misma_ruta(origen, destino)) else "1"
    print("\nTipo de operación:")
    print("   1. Copiar (conserva origen intacto)")
    print("   2. Mover  (reorganiza sin duplicar espacio; duplicados idénticos quedan en origen)")
    elec_op = input(f"Seleccione operación [{op_defecto}]: ").strip() or op_defecto
    copiar = elec_op != "2"

    empaquetar_zip = _pedir_si_no(
        "\n¿Empaquetar también en archivos .zip mensuales al finalizar?", defecto=False
    )
    verbose = _pedir_si_no("¿Mostrar detalle archivo por archivo (--verbose)?", defecto=False)
    hacer_simulacion = _pedir_si_no(
        "¿Ejecutar primero una simulación (--dry-run) antes de tocar archivos?", defecto=True
    )

    if hacer_simulacion:
        rc = procesar_migracion(
            dir_origen=origen,
            dir_destino=destino,
            modo=modo,
            estacion=estacion,
            recursivo=recursivo,
            copiar=copiar,
            dry_run=True,
            verbose=verbose,
        )
        if rc != 0:
            return rc

        if not _pedir_si_no("\n¿Desea aplicar estos cambios REALES ahora?", defecto=False):
            print("[CANCELADO] No se modificó ningún archivo.")
            return 0

    rc = procesar_migracion(
        dir_origen=origen,
        dir_destino=destino,
        modo=modo,
        estacion=estacion,
        recursivo=recursivo,
        copiar=copiar,
        dry_run=False,
        verbose=verbose,
    )

    if rc == 0 and empaquetar_zip:
        from empaquetar_fotos import procesar_empaquetado

        eliminar_sueltas = not copiar
        print("\n[INFO] Iniciando empaquetado mensual ZIP sobre el destino...")
        rc = procesar_empaquetado(
            dir_origen=destino,
            dir_destino=destino,
            eliminar_origen=eliminar_sueltas,
            dry_run=False,
            verbose=verbose,
        )

    return rc


def parse_arguments():
    parser = argparse.ArgumentParser(
        description=(
            "Migra y organiza fotos de coordinómetros al estándar <ESTACION>_YYYYMMDD_HHMMSS.jpg "
            "en la jerarquía <LADO>/<ESTACION>/<AÑO>/<AÑO-MES>/."
        )
    )
    parser.add_argument(
        "--modo",
        choices=("inbox", "arbol", "carpeta"),
        default="inbox",
        help="Alcance: 'inbox' (solo carpetas inbox de cada estación), 'arbol' (todo el árbol) o 'carpeta' (requiere --estacion).",
    )
    parser.add_argument(
        "--estacion", "-e",
        type=str,
        default=None,
        help="Identificador de estación (ej: DER-N2-X). Obligatorio en --modo carpeta.",
    )
    parser.add_argument(
        "--origen", "-i",
        type=str,
        default=None,
        help="Directorio de origen de las fotos.",
    )
    parser.add_argument(
        "--destino", "-o",
        type=str,
        default=None,
        help="Directorio de destino (por defecto igual a --origen).",
    )
    parser.add_argument(
        "--copiar", "-c",
        action="store_true",
        help="Copiar los archivos en lugar de moverlos (conserva el origen intacto).",
    )
    parser.add_argument(
        "--no-recursivo",
        action="store_true",
        help="En --modo carpeta, procesar solo archivos del primer nivel sin subcarpetas.",
    )
    parser.add_argument(
        "--plano",
        action="store_true",
        help="Guardar todas las fotos directamente en --destino sin crear subcarpetas <LADO>/<ESTACION>/<AÑO>/<AÑO-MES>.",
    )
    parser.add_argument(
        "--empaquetar-zip",
        action="store_true",
        help="Al finalizar la migración, empaquetar las fotos organizadas en archivos <AÑO>/<AÑO-MES>.zip con verificación CRC-32.",
    )
    parser.add_argument(
        "--excluir-carpetas",
        type=str,
        default=None,
        help="Lista de nombres de subcarpetas a excluir separadas por coma (defecto: tmp,temp,.git,__pycache__).",
    )
    parser.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="Modo simulación: muestra el resumen sin alterar ningún archivo.",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Salida detallada archivo por archivo.",
    )
    return parser.parse_args()


def main():
    # Si se invoca sin argumentos (por ejemplo desde main.py o doble clic), abrir modo interactivo
    if len(sys.argv) == 1:
        return ejecutar_interactivo()

    args = parse_arguments()

    if not args.origen:
        print("[ERROR] Debe especificar --origen <RUTA>.", file=sys.stderr)
        return 1

    origen = limpiar_ruta_usuario(args.origen)
    destino = limpiar_ruta_usuario(args.destino) if args.destino else origen
    excluir = (
        [c.strip() for c in args.excluir_carpetas.split(",") if c.strip()]
        if args.excluir_carpetas is not None
        else None
    )

    rc = procesar_migracion(
        dir_origen=origen,
        dir_destino=destino,
        modo=args.modo,
        estacion=args.estacion,
        recursivo=not args.no_recursivo,
        copiar=args.copiar,
        plano=args.plano,
        dry_run=args.dry_run,
        verbose=args.verbose,
        excluir_carpetas=excluir,
    )

    if rc == 0 and args.empaquetar_zip:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        from empaquetar_fotos import procesar_empaquetado

        rc = procesar_empaquetado(
            dir_origen=destino,
            dir_destino=destino,
            eliminar_origen=not args.copiar,
            dry_run=args.dry_run,
            verbose=args.verbose,
        )

    return rc


if __name__ == "__main__":
    sys.exit(main())
