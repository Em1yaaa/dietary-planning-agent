@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Please run the one-click project launcher first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" "scripts\switch_model.py" deepseek-v4.1-flash-1017 --apply
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
