#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Utilidad segura para limpiar carpetas temporales de diagnóstico (tmp / *_tmp)
en el repositorio de fotografías de coordinómetros.

Protege las fotografías originales: por defecto solo elimina paneles generados
por el detector 1D (*_diag.jpg / *_diag.png) dentro de carpetas tmp/, y elimina
la carpeta tmp únicamente si queda vacía.
"""

import argparse
import os
import sys
from typing import List, Tuple

ORIGEN_DEFECTO = r"E:\Datos Presa Chanlud\Coordinometros\Fotos"
SUFIJOS_DIAG = ("_diag.jpg", "_diag.jpeg", "_diag.png")


def _es_carpeta_tmp(nombre: str) -> bool:
    low = nombre.lower()
    return low == "tmp" or low.endswith("_tmp")


def escanear_tmp(origen: str, todo_tmp: bool = False) -> Tuple[List[str], List[str], int]:
    """
    Escanea recursivamente carpetas tmp / *_tmp bajo origen.

    Retorna (carpetas_tmp, archivos_objetivo, bytes_totales).
    """
    carpetas_tmp: List[str] = []
    archivos_objetivo: List[str] = []
    bytes_totales = 0

    for root, dirs, files in os.walk(origen):
        dirs[:] = sorted(dirs)
        nombre_actual = os.path.basename(root)
        if _es_carpeta_tmp(nombre_actual):
            carpetas_tmp.append(root)
            for fn in sorted(files):
                if todo_tmp or fn.lower().endswith(SUFIJOS_DIAG):
                    fp = os.path.join(root, fn)
                    archivos_objetivo.append(fp)
                    try:
                        bytes_totales += os.path.getsize(fp)
                    except OSError:
                        pass

    return carpetas_tmp, archivos_objetivo, bytes_totales


def ejecutar_limpieza(carpetas_tmp: List[str], archivos: List[str]) -> Tuple[int, int, int]:
    """Elimina los archivos objetivo y luego las carpetas tmp que hayan quedado vacías."""
    borrados = 0
    errores = 0
    carpetas_borradas = 0

    for fp in archivos:
        try:
            os.remove(fp)
            borrados += 1
        except OSError as e:
            print(f"  [ERROR] No se pudo borrar {fp}: {e}")
            errores += 1

    # Eliminar carpetas tmp de más profunda a menos profunda solo si están vacías
    for carpeta in sorted(carpetas_tmp, key=len, reverse=True):
        try:
            if os.path.isdir(carpeta) and not os.listdir(carpeta):
                os.rmdir(carpeta)
                carpetas_borradas += 1
        except OSError:
            pass

    return borrados, carpetas_borradas, errores


def asistente_interactivo() -> argparse.Namespace:
    print("============================================================")
    print("  LIMPIADOR DE CARPETAS tmp/ DE DIAGNÓSTICO (RSA)")
    print("============================================================\n")

    origen = input(f"Carpeta raíz a escanear [{ORIGEN_DEFECTO}]: ").strip().strip('"')
    if not origen:
        origen = ORIGEN_DEFECTO

    print("\nAlcance de limpieza dentro de carpetas tmp/:")
    print("  1. Solo paneles de diagnóstico 1D (*_diag.jpg / *_diag.png) [Recomendado]")
    print("  2. Todo el contenido de las carpetas tmp/ (incluye residuos antiguos)")
    op = input("Seleccione opción [1]: ").strip() or "1"
    todo_tmp = op == "2"

    return argparse.Namespace(origen=origen, todo_tmp=todo_tmp, ejecutar=False, interactivo=True)


def main() -> int:
    if len(sys.argv) == 1:
        args = asistente_interactivo()
    else:
        parser = argparse.ArgumentParser(
            description="Limpia archivos de diagnóstico en carpetas tmp/ (dry-run por defecto)."
        )
        parser.add_argument("--origen", default=ORIGEN_DEFECTO, help="Carpeta raíz donde buscar carpetas tmp/.")
        parser.add_argument(
            "--todo-tmp",
            action="store_true",
            help="Incluir cualquier archivo dentro de carpetas tmp/ (no solo *_diag.*).",
        )
        parser.add_argument(
            "--ejecutar",
            action="store_true",
            help="Ejecutar el borrado real (sin este flag solo muestra vista previa).",
        )
        args = parser.parse_args()
        args.interactivo = False

    origen = os.path.abspath(args.origen)
    if not os.path.isdir(origen):
        print(f"[ERROR] No existe la carpeta: {origen}")
        return 1

    print(f"\nEscaneando carpetas tmp/ en: {origen} ...")
    carpetas_tmp, archivos, total_bytes = escanear_tmp(origen, todo_tmp=args.todo_tmp)
    total_mb = total_bytes / (1024.0 * 1024.0)

    print("------------------------------------------------------------")
    print(f"  Carpetas tmp/ encontradas : {len(carpetas_tmp)}")
    print(f"  Archivos a eliminar       : {len(archivos)}")
    print(f"  Espacio a liberar         : {total_mb:.2f} MB")
    print("------------------------------------------------------------")

    if not archivos and not carpetas_tmp:
        print("[INFO] No hay archivos ni carpetas tmp/ pendientes de limpieza.")
        return 0

    if args.interactivo:
        conf = input("\n¿Confirmas la eliminación permanente de estos archivos? (s/N): ").strip().lower()
        if conf not in {"s", "si", "sí"}:
            print("[INFO] Operación cancelada. No se eliminó ningún archivo.")
            return 0
    elif not args.ejecutar:
        print("[DRY-RUN] Vista previa finalizada. Ejecuta con --ejecutar para borrar realmente.")
        return 0

    borrados, carpetas_borradas, errores = ejecutar_limpieza(carpetas_tmp, archivos)
    print(f"\n[OK] Archivos eliminados: {borrados} | Carpetas tmp vacías eliminadas: {carpetas_borradas} | Errores: {errores}")
    return 0 if errores == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
