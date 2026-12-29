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
if defined PY_CMD goto :have_python

echo.
echo Harness requires Python 3.10+, which was not found on this PC.
set "INSTALL_PY="
set /p "INSTALL_PY=Install Python 3.12 automatically now? [y/N]: "
if not defined INSTALL_PY goto :check_python_after_install
setlocal EnableDelayedExpansion
if /i not "!INSTALL_PY!"=="Y" if /i not "!INSTALL_PY!"=="YES" goto :check_python_after_install

endlocal
where winget >nul 2>&1
if not errorlevel 1 (
    echo Installing Python 3.12 via winget...
    winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
    call :refresh_path
    call :find_python
)

if defined PY_CMD goto :have_python

echo.
echo winget did not complete Python installation; downloading official Python 3.12 installer from python.org...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference='Stop'; " ^
    "$url='https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe'; " ^
    "$exe=Join-Path $env:TEMP ([guid]::NewGuid().ToString()+'.exe'); " ^
    "Write-Host ('Downloading ' + $url + '...'); " ^
    "Invoke-WebRequest -Uri $url -OutFile $exe -MaximumRedirection 0; " ^
    "$sig=Get-AuthenticodeSignature $exe; if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'CN=Python Software Foundation,') { throw 'Invalid Python installer signature' }; " ^
    "Write-Host 'Installing Python 3.12.8 (per-user, adding to PATH)...'; " ^
    "$p=Start-Process -FilePath $exe -ArgumentList '/quiet','InstallAllUsers=0','PrependPath=1','Include_test=0' -Wait -PassThru; " ^
    "exit $p.ExitCode"
call :refresh_path
call :find_python

:check_python_after_install
if defined PY_CMD goto :have_python

echo.
echo ERROR: Python 3.10+ is still not available.
echo Install Python 3.10+ from https://www.python.org/downloads/ (check "Add Python to PATH"^) and re-run Harness.bat.
pause
exit /b 1

:have_python
if defined PY_ARGS (
    "%PY_CMD%" %PY_ARGS% "%CLI_SCRIPT%" --pause-on-error %*
) else (
    "%PY_CMD%" "%CLI_SCRIPT%" --pause-on-error %*
)
exit /b %ERRORLEVEL%

:find_python
set "PY_CMD="
set "PY_ARGS="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=py"
    set "PY_ARGS=-3"
    exit /b 0
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python"
    exit /b 0
)
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_CMD=python3"
    exit /b 0
)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "PY_CMD=%%D\python.exe"
            exit /b 0
        )
    )
)
for /d %%D in ("%ProgramFiles%\Python3*") do (
    if exist "%%D\python.exe" (
        "%%D\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "PY_CMD=%%D\python.exe"
            exit /b 0
        )
    )
)
if defined ProgramFiles(x86) (
    for /d %%D in ("%ProgramFiles(x86)%\Python3*") do (
        if exist "%%D\python.exe" (
            "%%D\python.exe" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
            if not errorlevel 1 (
                set "PY_CMD=%%D\python.exe"
                exit /b 0
            )
        )
    )
)
exit /b 0

:refresh_path
for /f "usebackq tokens=*" %%P in (`powershell -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')"`) do (
    set "PATH=%%P"
)
exit /b 0
