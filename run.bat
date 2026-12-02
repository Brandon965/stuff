@echo off
setlocal
cd /d "%~dp0"
if not exist .venv (
  echo Creating virtual environment...
  python -m venv .venv || goto :err
  call .venv\Scripts\activate.bat
  pip install -r requirements.txt || goto :err
) else (
  call .venv\Scripts\activate.bat
)
start "" http://127.0.0.1:8787
python app.py
goto :eof
:err
echo.
echo Setup failed. Make sure Python 3.10+ is installed and on PATH.
pause
