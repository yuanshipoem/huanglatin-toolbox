@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else if exist "..\.venv\Scripts\python.exe" (
  set "PY=..\.venv\Scripts\python.exe"
) else (
  set "PY=python"
)
"%PY%" -u "tools\one_click_release.py" %*
if errorlevel 1 (
  echo.
  echo Release failed - see the messages above.
) else (
  echo.
  echo Release triggered - opening GitHub Actions in your browser.
)
echo.
pause >nul
