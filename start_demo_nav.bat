@echo off
chcp 65001 >nul 2>&1
title Strawberry Patrol - Navigation

python -c "import paramiko" >nul 2>&1
if errorlevel 1 (
    echo [Installing] paramiko...
    pip install paramiko
)

python "%~dp0_start_demo.py" nav

if errorlevel 1 (
    echo [FAILED] Launch failed!
    pause
    exit /b 1
)

pause
