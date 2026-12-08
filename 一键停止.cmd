@echo off
setlocal
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules;%PSModulePath%"
title Fotile Dietary Planning - Stop
cd /d "%~dp0"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\launcher.ps1" stop %*
set "RESULT_CODE=%ERRORLEVEL%"

if not "%RESULT_CODE%"=="0" (
    echo.
    echo Stop failed. Review the message above and .runtime\logs.
    echo Press any key to close this window...
    pause >nul
) else (
    timeout /t 2 /nobreak >nul 2>&1
)
exit /b %RESULT_CODE%
