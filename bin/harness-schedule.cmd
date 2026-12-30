@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    py -3 "%SCRIPT_DIR%harness-schedule" %*
    exit /b %ERRORLEVEL%
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    python "%SCRIPT_DIR%harness-schedule" %*
    exit /b %ERRORLEVEL%
)
python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    python3 "%SCRIPT_DIR%harness-schedule" %*
    exit /b %ERRORLEVEL%
)
echo ERROR: Python 3.10+ is required to run harness-schedule. >&2
exit /b 1
