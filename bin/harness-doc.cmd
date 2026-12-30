@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
py -3 -I -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    py -3 -I "%SCRIPT_DIR%harness-doc" %*
    goto :done
)
python -I -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    python -I "%SCRIPT_DIR%harness-doc" %*
    goto :done
)
python3 -I -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    python3 -I "%SCRIPT_DIR%harness-doc" %*
    goto :done
)
echo ERROR: Python 3.10+ is required to run harness-doc. >&2
exit /b 1

:done
exit /b %ERRORLEVEL%
