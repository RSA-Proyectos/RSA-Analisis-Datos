#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import subprocess
import sys


def verificar_entorno():
    print("====================================================")
    print("  SISTEMA DE ANÁLISIS DE COORDINÓMETROS (RSA)       ")
    print("====================================================")
    print(f"Ruta del intérprete: {sys.executable}")
    print(f"Versión de Python: {sys.version.splitlines()[0]}\n")

    if sys.version_info < (3, 8):
        print("  [ERROR] Se requiere Python 3.8 o superior.")
        return False

    print("  [OK] Entorno Python verificado correctamente.\n")
    return True


def ejecutar_script(nombre_script):
    ruta_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), nombre_script)

    if not os.path.exists(ruta_script):
        print(f"\n[ERROR] El archivo {nombre_script} no se encuentra en {ruta_script}")
        return

    print(f"\n[INICIANDO] Ejecutando: {nombre_script}...")
    try:
        subprocess.run([sys.executable, ruta_script], check=False)
    except KeyboardInterrupt:
        print("\n[INFO] Operación interrumpida por el usuario.")
    except Exception as e:
        print(f"\n[ERROR] Ocurrió un fallo inesperado al ejecutar el script: {e}")
    print("[FINALIZADO] Retornando al menú principal.\n")


def menu_principal():
    while True:
        print("====================================================")
        print("           MENÚ DE COORDINÓMETROS (RSA)             ")
        print("====================================================")
        print(" 1. Migrar y organizar fotos (migrar_nombres_fotos.py)")
        print(" 2. Empaquetar fotos en ZIP mensuales (empaquetar_fotos.py)")
        print(" 3. Analizar series temporales por estación (analizar_series_coordinometros.py)")
        print(" 4. Limpiar carpetas tmp/ de diagnóstico (limpiar_tmp_diagnostico.py)")
        print(" 5. Visualizar series temporales en mm (visualizar_series_coordinometros.py)")
        print(" 6. Preprocesar imágenes oscuras/opacas (preprocesar_imagenes.py)")
        print(" 7. Nivelar épocas con embalse y calibraciones (nivelar_series_coordinometros.py)")
        print(" 8. Exportar entrega diaria para Ingeniería Civil (exportar_entrega_ingenieria.py)")
        print(" 0. Salir")
        print("====================================================")

        opcion = input("Seleccione una opción: ").strip()

        if opcion == "1":
            ejecutar_script("migrar_nombres_fotos.py")
        elif opcion == "2":
            ejecutar_script("empaquetar_fotos.py")
        elif opcion == "3":
            ejecutar_script("analizar_series_coordinometros.py")
        elif opcion == "4":
            ejecutar_script("limpiar_tmp_diagnostico.py")
        elif opcion == "5":
            ejecutar_script("visualizar_series_coordinometros.py")
        elif opcion == "6":
            ejecutar_script("preprocesar_imagenes.py")
        elif opcion == "7":
            ejecutar_script("nivelar_series_coordinometros.py")
        elif opcion == "8":
            ejecutar_script("exportar_entrega_ingenieria.py")
        elif opcion == "0" or opcion.lower() == "q":
            print("\nSaliendo del sistema de análisis de coordinómetros. ¡Hasta luego!")
            break
        else:
            print("\n[ERROR] Opción no válida. Intente de nuevo.\n")


def main():
    if verificar_entorno():
        menu_principal()
    else:
        print("\n[CRÍTICO] No se puede iniciar el menú debido a fallos en el entorno.")
        sys.exit(1)


if __name__ == "__main__":
    main()
