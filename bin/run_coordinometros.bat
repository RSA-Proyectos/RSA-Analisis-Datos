@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
title Ejecutar Analisis Coordinometros - RSA
setlocal enabledelayedexpansion

:: Cambia el directorio activo de la consola a la raiz del repositorio (un nivel arriba de bin/)
cd /d "%~dp0.."

echo ====================================================
echo  Buscando gestor de entornos (micromamba/conda)...
echo ====================================================

:: 1. Inicializar variable ejecutable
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
    echo Por favor, instala micromamba/conda y asegurate de agregarlo al PATH del sistema.
    echo Ubicaciones buscadas:
    echo   - PATH ^(micromamba, conda^)
    echo   - %%USERPROFILE%%\micromamba.exe
    echo   - %%USERPROFILE%%\micromamba\micromamba.exe
    echo   - C:\Users\miltonrsa\micromamba.exe
    echo.
    pause
    exit /b 1
)

echo Usando ejecutable: %MAMBA_EXE%
echo.

:: 2. Verificar si el entorno 'rsa_coordinometro' existe; si no, crearlo automaticamente
"%MAMBA_EXE%" env list | findstr /i /c:"rsa_coordinometro" >nul 2>nul
if %errorlevel% neq 0 (
    echo ====================================================
    echo [INFO] No se encontro el entorno 'rsa_coordinometro'.
    echo Creando entorno virtual ligero desde envs/coordinometro/environment.yml...
    echo ====================================================
    if exist "envs\coordinometro\environment.yml" (
        call "%MAMBA_EXE%" env create -f envs\coordinometro\environment.yml --override-channels -c conda-forge -y
    ) else (
        call "%MAMBA_EXE%" create -n rsa_coordinometro --override-channels -c conda-forge python=3.11 pip -y
    )
    if !errorlevel! neq 0 (
        echo [ERROR] Error al crear el entorno virtual 'rsa_coordinometro'.
        pause
        exit /b 1
    )
    echo ====================================================
    echo [INFO] Entorno 'rsa_coordinometro' configurado exitosamente.
    echo ====================================================
)

:: 2.5 Verificar dependencias de vision y graficado (numpy, cv2, plotly) en 'rsa_coordinometro'
call "%MAMBA_EXE%" run -n rsa_coordinometro python -c "import numpy, cv2, plotly" >nul 2>nul
if %errorlevel% neq 0 (
    echo [INFO] Sincronizando dependencias ^(numpy, opencv-python-headless, plotly^)...
    call "%MAMBA_EXE%" install -n rsa_coordinometro --override-channels -c conda-forge numpy -y
    call "%MAMBA_EXE%" run -n rsa_coordinometro pip install opencv-python-headless plotly
)

echo Cargando Entorno Virtual 'rsa_coordinometro'...
echo ====================================================

:: 3. Ejecutar el menu de coordinometros (o pasar argumentos directos si se invocaron)
call "%MAMBA_EXE%" run -n rsa_coordinometro python src/coordinometros/main.py %*

echo ====================================================
echo  Ejecucion finalizada.
echo ====================================================
pause
