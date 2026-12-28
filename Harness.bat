@echo off
setlocal EnableExtensions
chcp 65001 >nul 2>&1
title Harness
set "PYTHONUTF8=1"

set "SCRIPT_DIR=%~dp0"
set "CLI_SCRIPT=%SCRIPT_DIR%bin\harness_cli.py"
set "PY_CMD="
set "PY_ARGS="

call :find_python
if not defined PY_CMD (
    echo.
    echo Harness requires Python 3, which was not found on this PC.
    set /p "INSTALL_PY=Install Python 3.12 automatically via winget now? [Y/n]: "
    if /i "%INSTALL_PY%"=="" set "INSTALL_PY=Y"
    if /i "%INSTALL_PY%"=="Y" (
        where winget >nul 2>&1
        if errorlevel 1 (
            echo ERROR: winget is not available on this system.
            echo Download Python 3 manually from https://www.python.org/downloads/
            pause
            exit /b 1
        )
        winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
        call :refresh_path
        call :find_python
    )
)

if not defined PY_CMD (
    echo.
    echo ERROR: Python 3 is still not available.
    echo Install Python 3 from https://www.python.org/downloads/ (check "Add Python to PATH"^) and re-run Harness.bat.
    pause
    exit /b 1
)

if defined PY_ARGS (
    "%PY_CMD%" %PY_ARGS% "%CLI_SCRIPT%" --pause-on-error %*
) else (
    "%PY_CMD%" "%CLI_SCRIPT%" --pause-on-error %*
)
exit /b %ERRORLEVEL%

:find_python
set "PY_CMD="
set "PY_ARGS="
py -3 --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py"
    set "PY_ARGS=-3"
    exit /b 0
)
python --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    exit /b 0
)
python3 --version >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python3"
    exit /b 0
)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" --version >nul 2>&1
        if not errorlevel 1 (
            set "PY_CMD=%%D\python.exe"
            exit /b 0
        )
    )
)
exit /b 0

:refresh_path
for /f "usebackq tokens=*" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do (
    set "PATH=%%P"
)
exit /b 0
