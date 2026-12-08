@echo off
setlocal
cd /d "%~dp0"

title {title}

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 运行环境还没初始化，请先双击「一键启动.cmd」完成一次启动。
    echo.
    pause
    exit /b 1
)

echo 不输入内容直接回车即可取消。
echo.
".venv\Scripts\python.exe" "scripts\switch_model.py"
set "result=%errorlevel%"
echo.
if not "%result%"=="0" (
    echo [未切换] 上面是失败原因，当前服务仍在用原来的模型。
) else (
    echo [完成] 新的模型已生效，刷新浏览器页面即可继续对话。
)
pause
exit /b %result%
