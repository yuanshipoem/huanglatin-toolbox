@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONIOENCODING=utf-8"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -u "tools\one_click_release.py" %*
) else (
  python -u "tools\one_click_release.py" %*
)
if errorlevel 1 (
  echo.
  echo Release failed - see the messages above.
) else (
  echo.
  echo Release triggered - opening GitHub Actions in your browser.
)
echo.
pause >nul
