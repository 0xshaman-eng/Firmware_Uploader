@echo off
REM Double-click entry point: runs setup (if needed) and launches the GUI.
REM Bypasses PowerShell execution-policy prompts for this single script run only.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
set EXITCODE=%ERRORLEVEL%

if %EXITCODE% NEQ 0 (
    echo.
    echo Install/launch failed. See messages above.
    pause
)
exit /b %EXITCODE%
