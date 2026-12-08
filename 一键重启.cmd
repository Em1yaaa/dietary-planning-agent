@echo off
setlocal
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules;%PSModulePath%"
title Fotile Dietary Planning - Restart
cd /d "%~dp0"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launcher.ps1" restart %*
set "RESULT_CODE=%ERRORLEVEL%"

if not "%RESULT_CODE%"=="0" (
    echo.
    echo Restart failed. Review the message above and .runtime\logs.
    echo Press any key to close this window...
    pause >nul
) else (
    timeout /t 3 /nobreak >nul 2>&1
)
exit /b %RESULT_CODE%
