@echo off
setlocal
set "TRACE_SCRIPT=%~dp0session-trace"
py -3 --version >nul 2>&1
if not errorlevel 1 (
    py -3 "%TRACE_SCRIPT%" %*
    exit /b %ERRORLEVEL%
)
python --version >nul 2>&1
if not errorlevel 1 (
    python "%TRACE_SCRIPT%" %*
    exit /b %ERRORLEVEL%
)
python3 "%TRACE_SCRIPT%" %*
exit /b %ERRORLEVEL%
