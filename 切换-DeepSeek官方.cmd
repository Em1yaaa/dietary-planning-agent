@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Please run the one-click project launcher first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" "scripts\switch_model.py" deepseek-official --apply
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
