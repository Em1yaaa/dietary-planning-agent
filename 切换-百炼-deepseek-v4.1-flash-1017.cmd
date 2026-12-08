@echo off
setlocal
cd /d "%~dp0"

title 切换模型 - 阿里百炼 DeepSeek V4.1 Flash 1017

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 运行环境还没初始化，请先双击「一键启动.cmd」完成一次启动。
    echo.
    pause
    exit /b 1
)

echo 正在切换到 阿里百炼 / DeepSeek V4.1 Flash（1017 稳定快照） ……
echo.
".venv\Scripts\python.exe" "scripts\switch_model.py" deepseek-v4.1-flash-1017 --apply
set "result=%errorlevel%"
echo.
if not "%result%"=="0" (
    echo [未切换] 上面是失败原因，当前服务仍在用原来的模型。
    echo.
    pause
    exit /b %result%
)
echo [完成] 已切换到 阿里百炼 / DeepSeek V4.1 Flash（1017 稳定快照），刷新浏览器页面即可继续对话。
timeout /t 3 /nobreak >nul 2>&1
exit /b 0
