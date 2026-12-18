@echo off
setlocal
set "PYTHONUTF8=1"
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Missing .venv\Scripts\python.exe. See README.md for setup.
    goto failed
)
".venv\Scripts\python.exe" studio_launcher.py stop %*
if not errorlevel 1 exit /b 0
:failed
if "%~1"=="" pause
exit /b 1
