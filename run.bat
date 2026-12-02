@echo off
setlocal
cd /d "%~dp0"
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
)
call .venv\Scripts\activate.bat
rem Quiet and fast when everything is already installed; picks up new dependencies after updates.
pip install -q -r requirements.txt || goto :err
start "" http://127.0.0.1:8787
python app.py
goto :eof
:err
echo.
echo Setup failed. Make sure Python 3.10+ is installed and on PATH.
pause
