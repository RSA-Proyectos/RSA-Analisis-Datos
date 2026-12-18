@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
title Prueba Detector 1D de Cable - Coordinometros RSA
setlocal enabledelayedexpansion

:: Cambia el directorio activo de la consola a la raiz del repositorio (un nivel arriba de bin/)
cd /d "%~dp0.."

echo ====================================================
echo  Buscando gestor de entornos (micromamba/conda)...
echo ====================================================

set "MAMBA_EXE="

where micromamba >nul 2>nul
if %errorlevel% equ 0 (
    set "MAMBA_EXE=micromamba"
    goto check_env
)

if exist "%USERPROFILE%\micromamba.exe" (
    set "MAMBA_EXE=%USERPROFILE%\micromamba.exe"
    goto check_env
)

if exist "%USERPROFILE%\micromamba\micromamba.exe" (
    set "MAMBA_EXE=%USERPROFILE%\micromamba\micromamba.exe"
    goto check_env
)

if exist "C:\Users\miltonrsa\micromamba.exe" (
    set "MAMBA_EXE=C:\Users\miltonrsa\micromamba.exe"
    goto check_env
)

where conda >nul 2>nul
if %errorlevel% equ 0 (
    set "MAMBA_EXE=conda"
    goto check_env
)

:check_env
if "%MAMBA_EXE%"=="" (
    echo [ERROR] No se encontro 'micromamba' ni 'conda' en el PATH ni en las rutas comunes.
    pause
    exit /b 1
)

echo Usando ejecutable: %MAMBA_EXE%
echo.

:: Verificar si el entorno 'rsa_coordinometro' existe; si no, crearlo desde envs/coordinometro/environment.yml
"%MAMBA_EXE%" env list | findstr /i /c:"rsa_coordinometro" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] Creando entorno 'rsa_coordinometro' desde envs\coordinometro\environment.yml...
    call "%MAMBA_EXE%" env create -f envs\coordinometro\environment.yml --override-channels -c conda-forge -y
    if !errorlevel! neq 0 (
        echo [ERROR] Error al crear el entorno 'rsa_coordinometro'.
        pause
        exit /b 1
    )
)

:: Verificar que numpy y cv2 esten disponibles; si faltan, sincronizar dependencias
call "%MAMBA_EXE%" run -n rsa_coordinometro python -c "import numpy, cv2" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] Instalando dependencias de vision (numpy, opencv-python-headless) en 'rsa_coordinometro'...
    call "%MAMBA_EXE%" install -n rsa_coordinometro --override-channels -c conda-forge numpy -y
    call "%MAMBA_EXE%" run -n rsa_coordinometro pip install opencv-python-headless
    if !errorlevel! neq 0 (
        echo [ERROR] No se pudieron instalar numpy/opencv en 'rsa_coordinometro'.
        pause
        exit /b 1
    )
)

echo Ejecutando prueba del detector 1D en 'rsa_coordinometro'...
echo ====================================================
call "%MAMBA_EXE%" run -n rsa_coordinometro python test/coordinometros/test_detector_1d_muestras.py %*

echo ====================================================
echo  Ejecucion finalizada.
echo ====================================================
pause
