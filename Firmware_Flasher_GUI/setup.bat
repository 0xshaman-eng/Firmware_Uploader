@echo off
REM Double-click entry point for setup.ps1
REM Bypasses PowerShell execution-policy prompts for this single script run only.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
set EXITCODE=%ERRORLEVEL%

echo.
if %EXITCODE% NEQ 0 (
    echo Setup failed. See messages above.
)
pause
exit /b %EXITCODE%
