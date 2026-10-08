@echo off
setlocal
title Fotile Dietary Planning - Deploy Server
cd /d "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\one_click_deploy.ps1" %*
set "RESULT_CODE=%ERRORLEVEL%"
echo.
if not "%RESULT_CODE%"=="0" (
    echo Deployment failed. Review the message above and .runtime\logs.
) else (
    echo Deployment completed successfully.
)
echo Press any key to close this window...
pause >nul
exit /b %RESULT_CODE%
