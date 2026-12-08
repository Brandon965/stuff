@echo off
setlocal
cd /d "%~dp0"
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat
rem Quiet and fast when everything is already installed.
pip install -q -r requirements.txt -r requirements-desktop.txt || goto :err
rem pythonw = no console window. If something goes wrong, look in data\desktop.log
start "" "%~dp0.venv\Scripts\pythonw.exe" desktop.py
goto :eof
:err
echo.
echo Setup failed. Make sure Python 3.10-3.13 is installed and on PATH.
echo (pywebview needs pythonnet, which may not have wheels for the newest Python yet.)
echo You can still use run.bat to run in your browser.
pause
