@echo off
setlocal
set "PYTHONUTF8=1"
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Set up Python 3.11+ once in this folder:
    echo   py -m venv .venv
    echo   .venv\Scripts\python.exe -m pip install -e .
    goto failed
)
".venv\Scripts\python.exe" studio_launcher.py start %*
if not errorlevel 1 exit /b 0
:failed
if "%~1"=="" pause
exit /b 1
