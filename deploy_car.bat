@echo off
chcp 65001 >nul 2>&1
title Deploy to Jetson

echo ============================================
echo   Deploy car/ to Jetson (auto-discover)
echo ============================================
echo.

python -c "import paramiko" >nul 2>&1
if errorlevel 1 (
    echo [Installing] paramiko...
    pip install paramiko
)

REM Manual IP: deploy_car.bat 192.168.1.100
if not "%1"=="" (
    python "%~dp0_deploy.py" --host %1 --local-dir "%~dp0car"
) else (
    python "%~dp0_deploy.py" --auto --local-dir "%~dp0car"
)

if errorlevel 1 (
    echo.
    echo [FAILED] Deploy failed!
    pause
    exit /b 1
)

echo.
pause
