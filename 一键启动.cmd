@echo off
setlocal
set "PSModulePath=%SystemRoot%\System32\WindowsPowerShell\v1.0\Modules;%PSModulePath%"
title Fotile Dietary Planning - Start All
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\one_click_start.ps1" %*
set "RESULT_CODE=%ERRORLEVEL%"
echo.
if not "%RESULT_CODE%"=="0" (
    echo Start failed. Review the message above.
) else (
    echo Neo4j, backend and frontend are running in the background.
)
echo Press any key to close this window...
pause >nul
exit /b %RESULT_CODE%
