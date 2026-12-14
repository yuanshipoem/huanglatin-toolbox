@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY if exist "%~dp0..\.venv\Scripts\python.exe" set "PY=%~dp0..\.venv\Scripts\python.exe"

if defined PY (
    "%PY%" "%~dp0main.py"
) else (
    python "%~dp0main.py"
)

if errorlevel 1 (
    echo.
    echo 程序异常退出。若提示缺少依赖，请先运行：
    echo   pip install -r requirements.txt
    pause
)
