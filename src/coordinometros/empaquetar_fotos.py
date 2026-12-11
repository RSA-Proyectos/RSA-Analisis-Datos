#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ==============================================================================
# Herramienta de Empaquetado Mensual ZIP de Fotos de Coordinómetros (Windows 11)
# Proyecto: RSA-Analisis-Datos
# Red Sísmica del Austro (RSA) - Universidad de Cuenca
# ==============================================================================
# Función:
#   1. Escanea fotografías estandarizadas (o legacy bajo carpetas de estación)
#      en el directorio origen.
#   2. Agrupa por (<LADO>, <ESTACION>, <AÑO>, <MES>) siguiendo la estructura
#      oficial del concentrador de la presa:
#      <DESTINO>/<LADO>/<ESTACION>/<AÑO>/<AÑO-MES>.zip
#   3. Empaqueta en modo append ('a') con compresión ZIP_DEFLATED compatible
#      nativamente con Windows 11, evitando miembros duplicados.
#   4. Valida integridad CRC-32 (zf.testzip()) antes de eliminar fotos sueltas
#      cuando se solicita modo mover (--eliminar-origen).
# ==============================================================================

import argparse
from collections import defaultdict
import os
import sys
import zipfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from migrar_nombres_fotos import (
    EXTENSIONES_IMAGEN,
    analizar_nombre_foto,
    inferir_estacion_desde_ruta,
    limpiar_carpetas_vacias,
    limpiar_ruta_usuario,
    obtener_lado,
    recolectar_archivos,
)


def procesar_empaquetado(
    dir_origen,
    dir_destino,
    estacion=None,
    eliminar_origen=False,
    dry_run=False,
    verbose=False,
):
    """Clasifica y empaqueta fotos en archivos mensuales <LADO>/<ESTACION>/<AÑO>/<AÑO-MES>.zip."""
    dir_origen = os.path.abspath(dir_origen)
    dir_destino = os.path.abspath(dir_destino)

    print("=" * 74)
    print("  EMPAQUETADO MENSUAL ZIP DE FOTOS DE COORDINÓMETROS (RSA)")
    print("=" * 74)
    print(f"  Dir. Origen    : {dir_origen}")
    print(f"  Dir. Destino   : {dir_destino}")
    if estacion:
        print(f"  Estación fija  : {estacion.upper()}")
    print(f"  Post-CRC-32    : {'ELIMINAR fotos sueltas' if eliminar_origen else 'CONSERVAR fotos sueltas'}")
    print(f"  Ejecución      : {'SIMULACIÓN (--dry-run)' if dry_run else 'REAL'}")
    print("=" * 74)

    if not os.path.isdir(dir_origen):
        print(f"[ERROR] El directorio de origen no existe: {dir_origen}", file=sys.stderr)
        return 1

    archivos = recolectar_archivos(dir_origen, recursivo=True)
    print(f"[INFO] Archivos escaneados en origen: {len(archivos)}")

    # Agrupar por (lado, estacion, ano, mes) -> lista de (ruta_orig, nombre_en_zip)
    lotes = defaultdict(list)
    omitidos = 0

    for ruta_orig in archivos:
        nombre = os.path.basename(ruta_orig)
        _, ext_raw = os.path.splitext(nombre)
        if ext_raw.lower() not in EXTENSIONES_IMAGEN:
            omitidos += 1
            continue

        est_archivo = estacion.upper() if estacion else inferir_estacion_desde_ruta(ruta_orig, dir_origen)
        meta = analizar_nombre_foto(nombre, estacion_forzada=est_archivo)
        if not meta:
            omitidos += 1
            if verbose:
                print(f"  [OMITIDO] No reconocido o sin estación: {ruta_orig}")
            continue

        est_final = meta["estacion"]
        lado = obtener_lado(est_final)
        clave = (lado, est_final, meta["ano"], meta["mes"])
        nombre_en_zip = f"{meta['nombre_base']}.{meta['extension']}"
        lotes[clave].append((ruta_orig, nombre_en_zip))

    if not lotes:
        print("[INFO] No se encontraron fotografías válidas para empaquetar.")
        return 0

    print(f"[INFO] Contenedores mensuales (.zip) a procesar: {len(lotes)}")

    total_agregadas = 0
    total_ya_en_zip = 0
    total_eliminadas = 0
    total_zips_ok = 0
    total_errores = 0

    for clave in sorted(lotes.keys()):
        lado, est, ano, mes = clave
        items = lotes[clave]
        ruta_zip = os.path.join(dir_destino, lado, est, ano, f"{ano}-{mes}.zip")
        rel_zip = os.path.relpath(ruta_zip, dir_destino)

        if dry_run:
            print(f"  [SIMULACIÓN] {rel_zip} <- {len(items)} foto(s)")
            total_agregadas += len(items)
            total_zips_ok += 1
            continue

        try:
            os.makedirs(os.path.dirname(ruta_zip), exist_ok=True)
            existentes = set()
            if os.path.exists(ruta_zip):
                with zipfile.ZipFile(ruta_zip, "r") as zf_read:
                    existentes = set(zf_read.namelist())

            agregadas_lote = 0
            ya_existentes_lote = 0
            rutas_para_borrar = []

            with zipfile.ZipFile(ruta_zip, "a", compression=zipfile.ZIP_DEFLATED) as zf:
                for ruta_orig, nombre_en_zip in items:
                    if nombre_en_zip in existentes:
                        ya_existentes_lote += 1
                        rutas_para_borrar.append(ruta_orig)
                        if verbose:
                            print(f"    [YA_EN_ZIP] {nombre_en_zip} en {rel_zip}")
                        continue

                    zf.write(ruta_orig, arcname=nombre_en_zip)
                    existentes.add(nombre_en_zip)
                    agregadas_lote += 1
                    rutas_para_borrar.append(ruta_orig)

            # Verificación de integridad CRC-32 tras cerrar el archivo ZIP
            with zipfile.ZipFile(ruta_zip, "r") as zf_test:
                archivo_corrupto = zf_test.testzip()

            if archivo_corrupto is not None:
                total_errores += 1
                print(
                    f"  [ERROR CRC-32] Archivo corrupto '{archivo_corrupto}' en {rel_zip}. "
                    "Se conservan los originales intactos.",
                    file=sys.stderr,
                )
                continue

            total_agregadas += agregadas_lote
            total_ya_en_zip += ya_existentes_lote
            total_zips_ok += 1

            eliminadas_lote = 0
            if eliminar_origen:
                for ruta_orig in rutas_para_borrar:
                    try:
                        os.remove(ruta_orig)
                        eliminadas_lote += 1
                    except OSError as e:
                        total_errores += 1
                        print(f"  [ERROR] No se pudo eliminar {ruta_orig}: {e}", file=sys.stderr)
                total_eliminadas += eliminadas_lote

            print(
                f"  [OK CRC-32] {rel_zip}: +{agregadas_lote} nuevas, "
                f"{ya_existentes_lote} ya existentes"
                + (f", {eliminadas_lote} eliminadas de origen" if eliminar_origen else "")
            )

        except Exception as e:
            total_errores += 1
            print(f"  [ERROR] Falló el empaquetado de {rel_zip}: {e}", file=sys.stderr)

    carpetas_limpiadas = 0
    if not dry_run and eliminar_origen and total_errores == 0:
        carpetas_limpiadas = limpiar_carpetas_vacias(dir_origen)

    print("-" * 74)
    print("  RESUMEN DE EMPAQUETADO ZIP")
    print("-" * 74)
    print(f"  Archivos .zip procesados (CRC OK) : {total_zips_ok}")
    print(f"  Fotos agregadas a ZIP             : {total_agregadas}")
    print(f"  Fotos ya presentes en ZIP         : {total_ya_en_zip}")
    if eliminar_origen and not dry_run:
        print(f"  Fotos sueltas eliminadas          : {total_eliminadas}")
    print(f"  Archivos omitidos (no fotos/otros): {omitidos}")
    print(f"  Errores encontrados               : {total_errores}")
    if carpetas_limpiadas > 0:
        print(f"  Subcarpetas vacías eliminadas     : {carpetas_limpiadas}")
    print("=" * 74)

    if dry_run:
        print("[DRY-RUN] Simulación completada. Ningún archivo ZIP fue creado ni borrado.")
    elif total_errores == 0:
        print("[OK] Empaquetado mensual ZIP finalizado exitosamente.")
    else:
        print("[ADVERTENCIA] Empaquetado finalizado con errores. Revise los mensajes anteriores.")

    return 0 if total_errores == 0 else 2


def _pedir_si_no(pregunta, defecto=True):
    sufijo = "[S/n]" if defecto else "[s/N]"
    resp = input(f"{pregunta} {sufijo}: ").strip().lower()
    if not resp:
        return defecto
    return resp in ("s", "si", "sí", "y", "yes")


def ejecutar_interactivo():
    """Flujo interactivo guiado para empaquetado mensual ZIP desde el menú."""
    print("\n" + "=" * 74)
    print("  ASISTENTE: EMPAQUETAR FOTOS EN ARCHIVOS ZIP MENSUALES")
    print("=" * 74)
    print("  Genera: <DESTINO>\\<LADO>\\<ESTACION>\\<AÑO>\\<AÑO-MES>.zip")
    print("  (verificando integridad CRC-32 en cada contenedor).")
    print("-" * 74)

    origen = limpiar_ruta_usuario(
        input("\nRuta de la carpeta ORIGEN con las fotos (Enter para volver):\n> ")
    )
    if not origen:
        return 0
    if not os.path.isdir(origen):
        print(f"[ERROR] La ruta de origen no es un directorio válido: {origen}")
        return 1

    destino_raw = limpiar_ruta_usuario(
        input("\nRuta de la carpeta DESTINO para los .zip (Enter para usar la misma carpeta origen):\n> ")
    )
    destino = destino_raw if destino_raw else origen

    estacion_raw = input(
        "\nEstación fija (Enter para detectar automáticamente desde nombres/carpetas): "
    ).strip().upper()
    estacion = estacion_raw if estacion_raw else None

    eliminar_origen = _pedir_si_no(
        "\n¿Eliminar las fotos sueltas después de verificar CRC-32 de cada ZIP?",
        defecto=False,
    )
    verbose = _pedir_si_no("¿Mostrar salida detallada (--verbose)?", defecto=False)
    hacer_simulacion = _pedir_si_no(
        "¿Ejecutar primero una simulación (--dry-run) antes de crear ZIPs?",
        defecto=True,
    )

    if hacer_simulacion:
        rc = procesar_empaquetado(
            dir_origen=origen,
            dir_destino=destino,
            estacion=estacion,
            eliminar_origen=eliminar_origen,
            dry_run=True,
            verbose=verbose,
        )
        if rc != 0:
            return rc

        if not _pedir_si_no("\n¿Desea generar los archivos ZIP REALES ahora?", defecto=False):
            print("[CANCELADO] No se creó ni modificó ningún archivo.")
            return 0

    return procesar_empaquetado(
        dir_origen=origen,
        dir_destino=destino,
        estacion=estacion,
        eliminar_origen=eliminar_origen,
        dry_run=False,
        verbose=verbose,
    )


def parse_arguments():
    parser = argparse.ArgumentParser(
        description=(
            "Empaqueta fotos de coordinómetros en contenedores mensuales "
            "<LADO>/<ESTACION>/<AÑO>/<AÑO-MES>.zip con verificación CRC-32."
        )
    )
    parser.add_argument("--origen", "-i", type=str, required=True, help="Directorio origen con fotos.")
    parser.add_argument(
        "--destino", "-o",
        type=str,
        default=None,
        help="Directorio destino para los ZIPs (por defecto igual a --origen).",
    )
    parser.add_argument(
        "--estacion", "-e",
        type=str,
        default=None,
        help="Estación fija (opcional si las fotos ya tienen prefijo estándar o están bajo carpetas de estación).",
    )
    parser.add_argument(
        "--eliminar-origen",
        action="store_true",
        help="Eliminar las fotos sueltas tras confirmar integridad CRC-32 (zf.testzip()).",
    )
    parser.add_argument("--dry-run", "-n", action="store_true", help="Modo simulación.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Salida detallada.")
    return parser.parse_args()


def main():
    if len(sys.argv) == 1:
        return ejecutar_interactivo()

    args = parse_arguments()
    origen = limpiar_ruta_usuario(args.origen)
    destino = limpiar_ruta_usuario(args.destino) if args.destino else origen

    return procesar_empaquetado(
        dir_origen=origen,
        dir_destino=destino,
        estacion=args.estacion,
        eliminar_origen=args.eliminar_origen,
        dry_run=args.dry_run,
        verbose=args.verbose,
    )


if __name__ == "__main__":
    sys.exit(main())
